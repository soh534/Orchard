"""THE WORLD (no assumption about a time duration: clustering on 1-minute or 15-minute candles and colouring 30-minute returns are one
rule, the world modelled as it is, never by the day).

THE SECURITIES AND THEIR FACTS, BY MOMENT (facts.json): one record per security - its permanent id (identity.permanent_id), the tickers
it carried as stretches of moments, its splits as moments (the start of the trading day a split applies from), its S&P membership as
stretches of moments (a change effective before the open: the day's start), its earnings releases as moments (the open of the first
session that trades on the news), its life (a stretch of moments: the start of its first candle to the end of its last - OPEN TO THE
RIGHT, None, while its listing is active: Polygon's `active` in the reference record; a security whose ticker a later one carries has
ended), and the facts the sources hold
without a date - today's: name, type, SIC, CIK, GICS, shares, the latest TTM EPS. EACH FROM EXACTLY ONE SOURCE:
    name / type / shares / class_shares / sic / cik   Polygon reference (ref/), for every holder; the ledger's facts for a security that no longer holds its ticker
    gics                                               the public constituents table, by the security (sp500_universe.set_over), only names it lists
    kind                                               the commodity-ETF list (COMMODITIES): commodity | stock
    eps                                                QUARTERS store (EDGAR XBRL), TTM diluted (dataset_meta._eps_ttm), holders only
    earn                                               EARN store (EDGAR 8-K 2.02), holders only
    stretches / split_moments / holder                 the identity ledger (identity.py) and the split feed, by security
    sp                                                 the public tables and the successions, by the security (sp500_universe.set_over)
  market cap is NOT a field (shares x close, computed where it is read); the display sector is derived at load (dataset_meta.display_sector).
Built from the identity ledger brought current over every ticker's priced sessions in the candle store (the whole-market read:
candle_store.read_ints by scope - before a security exists, only tickers do), the split feed, the index's change list and the fact
caches; written atomically, and beside them what they were built from (reads_path): built again when one of those is not what it was (stale).

THE MATRIX OF A SET AT A SIZE ({size}/{set}.json naming its cube, {set}~<built>.bin): names x THE SLOTS OF THE ONE CUT over the set's stretch, each cell what the one
accessor returns (candles.rows: real units, every known split applied by moment, NaN where there is no candle) - built name by name
through the accessor, kept on this machine as a memory-mapped float64 cube [name, slot, field] with its slots (start, end moments),
its ids and each name's first and last slot. BESIDE THE CUBE ITS CELLS' DIGESTS ({set}~<built>.cells, _digests; cells_id reads them): what a kept
derivation is keyed by, one read at any slot. A NEW LAY WRITES A NEW CUBE FILE and then replaces the json that names it (2026-10-13):
a reader maps the cube, and Windows refuses to replace a mapped file - the live server maps it in the very process whose worker
rebuilds it, and the gate's suite maps the same one; the json is read whole, never mapped, so it is replaced as
before. A cube the json no longer names is swept at the next build; one a process still maps is refused and left for a later sweep.
A NEW SESSION CONTINUES THE CUBE IN PLACE (2026-11-04, build_matrix): each lay leaves room, and a cell past the slots the json lists is never read.
The world set at one size is what dataset_query serves to every consumer of the old
per-day dataset (securities.bin, one row per trading day - retired) until steps 2-6 ask by (set, size, stretch); a set at another size
over a stretch is the same build over that stretch (step 2+). A matrix belongs to the facts it was built with (facts_built).

THE LIQUIDITY FLOOR over slots (floor_mask): the rule unchanged - the median of a TRADING DAY's dollars (its close x its shares) over the
last LOOK trading days ended by the candle's end, none until MIN_OBS are in, >= floor - a trading day is a calendar unit: its shares are
the sum of its candles', its close the last of them, so the number is the same at every candle size by construction.

Run: python world.py            (the facts, then the world matrix at 1D, when stale)
     python world.py --selftest (the rigs: the facts' provenance on the built file, the matrix laid by hand, the floor over slots by hand)"""
import bisect
import collections.abc
import contextlib
import functools
import hashlib
import io
import json
import os
import shutil
import sys
import threading
import time
import zipfile
from pathlib import Path

import env                                               # before any native library: OpenBLAS reads its thread count as it loads (env.py)
import answered
import asking
import numpy as np

import said as refusal                                   # a failure said as the reply's words (said.refused); not `_said`, which is the facts' own function below

for _stream in (sys.stdout, sys.stderr):                 # a log line must never fail a build under a redirected stdout (cp1252): utf-8, replace
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass

import factstore
import fileio
import paths
import exchange_time as XT
from paths import fact_file
import reference
import releases

SET = "@world"                                           # the world set: every security the store holds
FIELDS = ("o", "h", "l", "c", "v", "vw", "n")            # the matrix's fields: the one accessor's columns (v in shares; n a count)
EVERY_PART = (True, True, True)
CUT = ("1D", EVERY_PART)                                 # THE WORLD MATRIX'S CUT, named once: the size and the parts build lays it at, what stale() and read_now's clock read - this code's own, never a file's word
LOOK = 63                                               # trading days the liquidity floor's median looks back over
MIN_OBS = 30                                             # ... and needs before it judges
COMMODITIES = ["GLD", "IAU", "SLV", "CPER", "PPLT", "PALL", "DBB", "USO", "BNO", "UNG",
               "UGA", "DBA", "CORN", "WEAT", "SOYB", "CANE", "DBC", "PDBC"]
HERE = Path(__file__).resolve()


class IdentityIncomplete(Exception):
    """The ledger does not yet say who some tickers were: the build refuses rather than key a record by a label."""
    def __init__(self, msg, missing):
        super().__init__(msg)
        self.missing = missing


def _facts_code():
    """The code a facts file is built by (its `code`): its own, the identity ledger's, which decides who each record is, and the index's, which decides who is in it -
    and the curated facts in git they read (_curated): what is in git is the code, so its content is in the key, never its file's time (a checkout's own fact)."""
    import kept
    return kept.code_id(*_facts_roots()) + "+" + _curated()


def builder():
    """THE CODE THAT BUILDS THIS WORLD: the facts' builder and the cube's, as one id - two codes laying one location must say the same one."""
    return _facts_code() + "/" + _cube_code()


WORLD = None                                             # THIS CODE'S WORLD, as location() read it (None until then): read through location() alone


def location():
    """WHERE THIS CODE'S WORLD IS (A WORLD IS KEYED BY WHAT MADE IT, 2026-12-21): the root of every world (paths.WORLDS) / a short id of the code
    that builds it (builder) - the same builder names the same folder, another builder another, so two builders never write one folder and no
    person names it. Read once per process, as its code is one version for its whole life."""
    global WORLD
    if WORLD is None:
        WORLD = paths.WORLDS / hashlib.sha256(builder().encode("utf-8")).hexdigest()[:16]
    return WORLD


_CURATED = []


def _curated():
    """THE CURATED FACTS IN GIT THE FACTS' BUILD READS, by their content: the confirmed corrections (identity) and the index's successions
    (sp500_universe) - read once per process, as its code is one version for its whole life."""
    if not _CURATED:
        import sp500_universe as spu
        _CURATED.append(_text_id((paths.CORRECTIONS, spu.SUCCESSIONS)))
    return _CURATED[0]


def _text_id(files):
    """THE ID OF FILES' TEXT: their content with its line endings made one (a checkout's line endings are the checkout's fact, as a file's time
    is: one commit gives one id checked out either way); a file not there is said so -> 16 hex digits."""
    return hashlib.sha256(b"|".join((p.read_bytes().replace(b"\r\n", b"\n").replace(b"\r", b"\n") if p.exists() else b"-") for p in files)).hexdigest()[:16]


def _facts_roots():
    import identity as idn
    import sp500_universe as spu
    import index_list as ixl
    return (build_facts, _priced, _frame, _Market, _Prices, _Traded, _across, _earn_moments, _said, _spans, _write_facts, _reads, _sources, _unmoved, factstore.words, idn, spu, ixl)   # what the facts say, and the form in which they name what they were built from


def _cube_code():
    """The code a cube's cells are laid by: the one read of a name's candles, their laying on the slots, the fields kept."""
    import kept
    return hashlib.sha256((kept.code_id(_cells_of, lay, _digests, _Reading, _remember) + repr(FIELDS)).encode()).hexdigest()


def facts_path():
    return location() / "facts.json"


def reads_path():
    """WHAT THE NEWEST FACTS WERE BUILT FROM, beside them: {facts: the stamp of the facts it speaks of, read: _reads as the build found it}."""
    return location() / "facts.read"


def facts_file(built):
    """THE FACTS A CUBE WAS BUILT FROM, KEPT UNDER THEIR STAMP (2026-10-14): facts~<built>.json beside facts.json (the builder's newest).
    A reader loads the pair the matrix json names (its facts_built), so a newer facts.json landing minutes before its cube refuses
    nothing: the world a process reads is always one version."""
    return location() / ("facts~" + built.replace("-", "").replace(":", "") + ".json")


def named_facts():
    """EVERY FACTS STAMP A STANDING VIEW NAMES, read from the disk at this moment: the facts_built of every json under the world's size
    folders (the matrix of every size and set, the universes' cube at every size) -> the stamped files' names. None when one of them cannot
    be read: what it names is then unknown, and nothing may be swept on a guess."""
    out = set()
    for j in location().glob("*/*.json"):
        try:
            fb = fileio.read_json(j).get("facts_built")
        except (OSError, ValueError):
            return None
        if fb:
            out.add(facts_file(fb).name)
    return out


def _hold_facts(built, hold):
    """THE FACTS A WRITER STANDS ON, HELD OPEN until it has written the json naming them (`hold`: its contextlib.ExitStack): a file a process
    holds open cannot be removed on this machine (Windows refuses the unlink: PermissionError, which sweep_facts leaves for its next sweep - the
    rule the sweep leans on, proved by its rig), so a facts build and a sweep landing during a lay never leave its json naming a removed file.
    -> the facts, read through the handle's own file."""
    hold.enter_context(open(facts_file(built), "rb"))
    return load_facts(built)


def sweep_unnamed(newest):
    """THE SWEEP KEEPS WHAT THE STANDING VIEWS NAME (2026-12-15): the stamped facts no json under the world names (named_facts, read now) and
    the newest (`newest`, a stamp) is not, removed - one a writer holds open stays (_hold_facts); a json that cannot be read sweeps nothing."""
    named = named_facts()
    return [] if named is None else sweep_facts(named | {facts_file(newest).name})


def sweep_facts(keep):
    """The stamped facts files other than `keep` (names), removed; one a process holds open is refused by Windows and left for the next sweep."""
    gone = []
    for p in location().glob("facts~*.json"):
        if p.name not in keep:
            try:
                p.unlink()
                gone.append(p.name)
            except PermissionError:
                pass
    return gone


def load_world(size, set_name=SET):
    """THE WORLD A READER LOADS: (facts, matrix) - the matrix the json names with the facts it was built from (its facts_built); with no
    matrix yet (a cold machine) the newest facts alone, the matrix None."""
    if matrix_json(size, set_name).exists():
        mx = held_through(load_matrix(size, set_name), XT.by_now(None))
        facts = load_facts(mx["facts_built"])
        _PENDING[mx["facts_built"]] = _pending_of(facts)
        mx["units"] = Units(mx["ids"], mx["facts_built"])
        return facts, mx
    try:
        return load_facts(), None
    except FileNotFoundError as e:
        raise NoWorldYet("no world on this machine yet: %s" % e) from e


class NoWorldYet(FileNotFoundError):
    """NO WORLD ON THE MACHINE YET (a cold machine before its first build): born of the moment, not of what was asked - an ask that failed on it is
    asked again (transient) until the world is there."""
    transient = True


# ---------------------------------------------------------------- THE UNITS OF A CELL -------------------------------------------------
# THE CELLS HAVE ONE HOME: a cube's cells (the kept matrix's "cube", the universes' cube's "cube", a view's _cube) are read in this file
# alone, and every reader elsewhere asks through a door here, so the units known at now are applied once and no reader can forget them
# (_one_home_selftest reads the tree: a subscript of a "cube" or a _cube outside this file is red, naming the file and line). Inside it the
# cells are touched by: the laying, which writes them (keep_cube and the lay it drives; build's kept matrix); the doors, which read them
# for the readers - Matrix.vals and Matrix.take (every view, so every measure, the engine and the indicators), held_rows through _holder
# (the page's candles, candles.rows where the world holds them), a built matrix's rows copied from the universes' cube (matrix), and
# record_cells (dataset_query's series and values); the identities, which read the digests laid beside them (read_ids, _digest_through,
# holder_version, the membership's key); and the rigs, which lay hand cubes and compare cells as laid. That list is held by each door's
# own rig (its break red), not by the tree rig: inside this file the word "cube" also names the cube dict and a rig's hand cube, and a list
# of the functions allowed would be a catalogue kept beside the code.
PRICES = ("o", "h", "l", "c", "vw")                       # the fields in dollars a share: a split not yet known divides them back out
VOLUMES = ("v", "mfv", "lit")                             # the fields in shares: a split not yet known multiplies them back
_PENDING = {}                                             # a facts stamp -> its splits, as [(moment, name, factor)] sorted by moment


def units_after(split_moments, t):
    """THE ONE DEFINITION OF A SPLIT NOT YET KNOWN (a split applies from its trading day's start): the product of the factors of the
    splits whose moment is at or after t - 1.0 when none. A cell holds every split the facts know; at the moment t a price is its cell
    divided by this, a volume multiplied by it."""
    f = 1.0
    for at, fac in split_moments:
        if at >= t:
            f *= fac
    return f


def _pending_of(facts):
    """Every split the facts know, as (moment, name, factor), by moment."""
    return sorted((int(at), sec["t"], float(fac)) for sec in facts["securities"] for at, fac in sec["split_moments"])


def _pending(built):
    """The splits of the facts of the stamp `built` (the ones a cube was laid from), read once per process - AT THE VIEW'S LOAD (load_world,
    the universes' cube), never later: a Units asks only the memory (_PENDING), so a long-lived reader never reads a facts file a later
    sweep has removed."""
    if built not in _PENDING:
        _PENDING[built] = _pending_of(load_facts(built))
    return _PENDING[built]


class Units:
    """THE UNITS OF A CUBE'S CELLS AT THIS INSTANCE'S NOW (THE INSTANCE'S MOMENT BOUNDS EVERY READ): a cell holds every split the facts
    know, and a split whose moment lies after now is not known here - each row's factor (units_after of its splits at now) is what a
    price of it is divided by and a volume multiplied by as the cell leaves the cube. `of(rows)`: the factors of those rows, None when
    every row's is 1.0 - on an instance at or past every split the facts know (the machine's own clock) the cells themselves, nothing
    computed past one comparison of the clock. Derived again when the clock passes the next split it holds pending."""

    def __init__(self, names, built):
        self._names, self._built = names, built                  # the cube's rows, and the facts it was laid from (read on the first ask)
        self._row = None
        self._until, self._F = None, None

    def _derive(self, now):
        if self._row is None:
            self._row = {t: i for i, t in enumerate(self._names)}
        pending = _PENDING[self._built]                          # read at the view's load (_pending), never here
        k = bisect.bisect_left(pending, (now,))
        later = [(at, t, f) for at, t, f in pending[k:] if t in self._row]
        if later:
            F = np.ones(len(self._names))
            for _at, t, f in later:
                F[self._row[t]] *= f
            self._F = F
        else:
            self._F = None
        self._until = later[0][0] if later else None              # the next split moment that would change the factors

    def factors(self):
        """Each row's factor (an array over the cube's rows), or None when all are 1.0."""
        if self._row is None or (self._until is not None and XT.by_now(None) > self._until):
            self._derive(XT.by_now(None))
        return self._F

    def key(self):
        """What the units at now add to the key of anything kept from these cells: the factors' bytes, b"" when all are 1.0."""
        F = self.factors()
        return b"" if F is None else F.tobytes()

    def of(self, rows):
        F = self.factors()
        return None if F is None else F[np.asarray(rows, dtype=np.int64)]


def as_known(block, fields, f):
    """A block of cells (rows first, the field the last axis or one field named) in the units known at now: prices divided by each
    row's factor `f`, volumes multiplied - the one arithmetic of the units door. `fields`: the field names of the last axis, or one name."""
    if f is None:
        return block
    out = np.array(block, dtype=np.float64)
    shape = (len(f),) + (1,) * (out.ndim - 1)
    fr = np.asarray(f, dtype=np.float64).reshape(shape)
    if isinstance(fields, str):
        if fields in PRICES:
            return out / fr
        if fields in VOLUMES:
            return out * fr
        return out
    fr = fr[..., 0]
    for k, fn in enumerate(fields):
        if fn in PRICES:
            out[..., k] = out[..., k] / fr
        elif fn in VOLUMES:
            out[..., k] = out[..., k] * fr
    return out


def record_cells(mx, row, first, last, field):
    """A record's cells of one field over its slots [first..last] of the kept matrix `mx`, as they leave the cube: in the units known at
    now (as_known by the row's factor) - the door dataset_query's series and values read a record's numbers through."""
    cells = mx["cube"][row, first:last + 1, FIELDS.index(field)]
    f = None if mx.get("units") is None else mx["units"].of([row])
    return cells if f is None else as_known(np.asarray(cells)[None], field, f)[0]


def units_id(f):
    """What a row's factor adds to the identity of what was read of it (name x 2, uint64; zero where the factor is 1.0): cells read in
    other units are another read, so nothing is kept under an identity that does not say which units it read; on the machine's own clock
    every factor is 1.0 and every identity is the cells' own."""
    f = np.asarray(f, dtype=np.float64)
    out = np.zeros((len(f), 2), dtype=np.uint64)
    for i in np.flatnonzero(f != 1.0):
        d = hashlib.blake2b(np.float64(f[i]).tobytes(), digest_size=16).digest()
        out[i, 0], out[i, 1] = int.from_bytes(d[:8], "little"), int.from_bytes(d[8:], "little")
    return out


def held_through(mx, t):
    """THE KEPT MATRIX AS HELD THROUGH THE MOMENT t (THE INSTANCE'S MOMENT BOUNDS EVERY READ): its slots ended by t, each row's last slot
    among them, and `cut` saying whether any laid slot ended after t - the same cells, nothing copied. A reader loads the world through
    its now (load_world), so held_rows, laid_through, world.matrix, the digests, the records' windows and every reader above them stand
    at the instance's moment; the universes' cube at every other size is read through now the same way (cube). The machine lays a slot
    only once it has ended, so on the machine's own clock this is the matrix itself."""
    ends = mx["ends"]
    k = int(np.searchsorted(ends, int(t), side="right"))
    if k >= len(ends):
        return dict(mx, cut=False)
    return dict(mx, starts=mx["starts"][:k], ends=ends[:k], last=np.minimum(mx["last"], k - 1), cut=True)


def matrix_json(size, set_name=SET):
    """The matrix's json: its shape, slots, ids and the name of the cube file holding its cells (`file`)."""
    return size_folder(size) / (set_name + ".json")


def sweep_cubes(json_p):
    """The cube files beside the json that it does not name, removed; one a process still maps is refused by Windows and left for the
    next sweep (the live server frees its old world when it loads the new one)."""
    keep = fileio.read_json(json_p).get("file") if json_p.exists() else None
    keep = Path(keep).stem if keep else None
    stem = json_p.stem
    gone = []
    for p in json_p.parent.glob(stem + "*"):
        if p.suffix in (".bin", ".cells", ".read") and p.stem != keep and (p.stem == stem or p.name.startswith(stem + "~")):
            try:
                p.unlink()
                gone.append(p.name)
            except PermissionError:
                pass
    return gone


def version(size, set_name=SET):
    """The world's version a loader keys its caches on: the matrix json's modification time once one exists (it names its cube and its
    facts: the pair changes only with it), else the newest facts file's."""
    try:
        return (0.0, fileio.stat(matrix_json(size, set_name)).st_mtime)    # one look at the file (every read of the dataset asks it)
    except FileNotFoundError:
        pass
    f = facts_path()
    return (fileio.stat(f).st_mtime if f.exists() else 0.0, 0.0)


# ---------------------------------------------------------------- A LAID CELL WAS RESTATED (2026-12-16) -----------------------------
# THE WORLD'S CLOCK OF ITS OWN PAST: the store's fix log (candle_store.log_fix, fix_seq) one layer up. A laying that writes again a cell the
# world had laid - a correction, a split, a reach stepped back, a cube laid anew over one that served, the facts its readers' units come
# from - says it BEGAN before the first such cell is written and ENDED once its last cell, its digests and its json are written. A laying
# that only adds cells past what was laid never touches it. A reader that keeps what it made from the world (kept.world_stood) reads the
# clock before its first read and again before it keeps anything: a laying begun between, or under way at either end, and it keeps nothing.
# The cube is a memory map written in place, so no reader can hold the cells it read: this clock is how one knows they stood.

def _restated_path():
    return location() / "restated.log"


def _restated_entries():
    """The clock's lines as written; a line met mid-write (only ever the last) is not yet said - the writer writes no cell before it is."""
    try:
        text = _restated_path().read_text(encoding="utf-8")
    except FileNotFoundError:
        return []
    out = []
    for line in text.splitlines():
        try:
            out.append(json.loads(line))
        except ValueError:
            pass
    return out


def _restated_say(entry):
    p = _restated_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    with fileio.FileLock(p.with_suffix(".lock")):
        if "began" in entry:
            entry = dict(entry, seq=sum(1 for e in _restated_entries() if "began" in e) + 1)
        with open(p, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(entry) + "\n")
    return entry


def restated():
    """THE WORLD'S CLOCK OF RESTATED CELLS: (how many restating layings have begun, whether one is under way - begun and not ended, its
    writer living, or dead while the cube it wrote is one the world still holds (its json stands): a dead one's cells count as moved until
    that writer's next laying ends, _Restating.ended; a cube no json names is read by nobody and holds nothing up). One look at the log's
    file when it has not grown since the last read and nothing was open (a line is only ever appended)."""
    p = _restated_path()
    try:
        st = os.stat(p)
        mark = (str(p), st.st_mtime_ns, st.st_size)
    except FileNotFoundError:
        return 0, False
    hit = _RESTATED.get("read")
    if hit is not None and hit[0] == mark:
        return hit[1]
    es = _restated_entries()
    began = [e for e in es if "began" in e]
    ended = {e["ended"] for e in es if "ended" in e}
    open_ = [e for e in began if e["seq"] not in ended]
    got = (len(began), any(fileio.held(location() / e["lock"]) or (location() / e["began"]).exists() for e in open_))
    if not open_:
        _RESTATED["read"] = (mark, got)
    return got


_RESTATED = {}                                   # the clock as last read, by its file's size and time, when nothing was open (restated)


def _writes(json_p):
    """THE WRITER A LAYING IS: the json of the cube it writes, as the world folder names it."""
    try:
        return Path(json_p).relative_to(location()).as_posix()
    except ValueError:
        return Path(json_p).as_posix()


def stopped(json_p):
    """Did a laying of the cube whose json is `json_p` stop after it began restating - its lock let go, its began never ended? Its writer's
    next laying ends it (a caller that skips a current cube asks this: world.stale)."""
    return _Restating(json_p).owed()


class _Restating:
    """ONE LAYING OF ONE WRITER (the cube it writes, by its json), as the clock hears it. ONE LOCK PER WRITER (2026-12-16): beside the cube's
    json (<json stem>.restating.lock), standing for good as every lock's file does (fileio.FileLock), held from a laying's began to its end -
    so a living laying is told from a dead one (fileio.held), and two layings of one writer restate one at a time."""

    def __init__(self, json_p):
        self.what, self.seq, self._lock = _writes(json_p), None, None
        self.lock = Path(self.what).with_suffix(".restating.lock").as_posix()   # under the world's folder, as `what` is

    def _open(self):
        es = _restated_entries()
        ended = {e["ended"] for e in es if "ended" in e}
        return [e for e in es if e.get("began") == self.what and e["seq"] not in ended]

    def owed(self):
        """Did a laying of this writer stop after it began restating (its lock let go, its began never ended)?"""
        return any(e["seq"] != self.seq and not fileio.held(location() / e["lock"]) for e in self._open())

    def began(self):
        """Said before the first laid cell is written again; once per laying. The writer's lock is taken first, so a reader of the clock tells
        a living writer from a dead one (fileio.held)."""
        if self.seq is not None:
            return
        self._lock = fileio.FileLock(location() / self.lock, wait=None).__enter__()
        self.seq = _restated_say({"began": self.what, "lock": self.lock, "at": time.time()})["seq"]

    def ended(self):
        """Said once every cell, digest and json of the laying is written: its own began ended, and any stopped one's of this writer (owed),
        restating or not - the writer's own rule has read again what that one left (each row names what it read, _Reading: a row whose
        reading differs from what the store answers now is read again), and a pass that finds nothing to read again has nothing left. A
        stopped one is one whose lock nobody holds, or whose lock is the one this laying holds (began after it stopped: one lock per writer)."""
        for e in self._open():
            if e["seq"] == self.seq or (self._lock is not None and e["lock"] == self.lock) or not fileio.held(location() / e["lock"]):
                _restated_say({"ended": e["seq"], "at": time.time()})
        self.let_go()

    def let_go(self):
        if self._lock is not None:
            self._lock.__exit__(None, None, None)
            self._lock = None


@contextlib.contextmanager
def restating(json_p):
    """A LAYING OF THE WRITER OF THE CUBE WHOSE JSON IS `json_p`, AS THE CLOCK HEARS IT: yields its _Restating (began); ended when the laying
    returns. A laying that raises lets its lock go with its began open: stopped, so the clock says under way until this writer's next laying ends."""
    r = _Restating(json_p)
    try:
        yield r
    except BaseException:
        r.let_go()
        raise
    r.ended()


# ---------------------------------------------------------------- the facts ---------------------------------------------------------
PRICED = ("h", "l", "c")                                  # WHAT THE FACTS READ OF A SESSION'S CANDLE: its close and what it traded through. _frame takes these columns and no other, and stale() asks the store of these alone


def _spans(sessions):
    """Each session's trading day as moments: (where it begins, where it ends)."""
    return XT.stretches(XT.Calendar.xnys(), [(d, d) for d in sessions])


class NoWholeMarket(RuntimeError):
    """The archive keeps no whole-market replies of the candles the facts are made from: what every ticker traded is not known, and no other
    reply is read for it."""


def _frame(size, session, start, place, arch):
    """ONE SESSION OF THE WHOLE MARKET AS THE FACTS READ IT, from the frame of the pack it is held by -> (the tickers, dash form, whose candle begins at the
    session's `start` and has a close; PRICED of each, a row a field, in the store's cells)."""
    import candle_store as cstore
    who, rows = cstore.market_rows(size, session, place, arch, XT.Calendar.xnys())
    col = cstore.FIELDS.index
    ok = (rows[:, col("start")] == start) & (rows[:, col("c")] != cstore.NULL)
    return [t.replace(".", "-") for t, k in zip(who, ok.tolist()) if k], rows[ok][:, [col(f) for f in PRICED]].T


class _Market:
    """WHAT EVERY TICKER TRADED, KEPT BY THE FRAMES IT WAS READ FROM: the sessions each ticker has a close on, and the prices the facts' build asks of
    (a boundary's two sides, a split's, the closes since a ticker was last asked about). A session's identity is the frame of the pack that holds it
    (candle_store.market_restated), and a frame never changes: what was kept of a session still held by its frame stands, one held by another is read
    from that, and a price not asked before is read from its session's. From nothing is every session moved - one rule, and the same answers.
    Kept at the kept root under the pack and the code that reads a frame, never under the facts' code: a landing that changes how facts are made
    and not this reading finds it there."""

    def __init__(self, sessions, held, size, arch):
        import candle_store as cstore
        import candles_archive as arc
        import kept
        import polygon_fetch as pf
        self.size, self.arch, self.sessions, self.places = size, arch, sessions, [held[d] for d in sessions]
        self.starts = [a for a, _b in _spans(sessions)]
        code = kept.code_id(_Market, _frame, cstore.market_rows, cstore.encode, arc.in_sessions, arc._results)
        self.path = paths.kept_dir("facts") / ("prices~%s.npz" % hashlib.sha256(("%s|%s|%s" % (arc.path_of(cstore.archive_size(size), pf.MARKET, arch), size, code)).encode("utf-8")).hexdigest()[:16])
        names, were, places, bits, at, px = self._left()
        at_of = {d: j for j, d in enumerate(sessions)}
        stands = [(k, at_of[d]) for k, (d, i) in enumerate(zip(were, places)) if d in at_of and self.places[at_of[d]] == i]
        self.row, self.tables = {t: i for i, t in enumerate(names)}, {}
        self.read = sorted(set(range(len(sessions))) - {j for _k, j in stands})
        for j in self.read:
            self._table(j)
        self.traded = np.zeros((len(self.row), len(sessions)), dtype=bool)
        if stands:
            self.traded[:len(names), [j for _k, j in stands]] = np.unpackbits(bits, axis=1, count=len(were))[:, [k for k, _j in stands]]
        for j, (rows, _px) in self.tables.items():
            self.traded[rows, j] = True
        now = dict(stands)
        self.known = {(i, now[k]): x for i, k, x in zip(at[0].tolist(), at[1].tolist(), zip(*px.tolist())) if k in now}
        self.asked, self.whole = {}, (len(self.read) == 0 and len(were) == len(sessions))

    def _left(self):
        """What was kept: the tickers, the sessions, the frame each was read from, who traded on which (a bit each), the prices asked and where."""
        try:
            with np.load(io.BytesIO(fileio.read_bytes(self.path)), allow_pickle=False) as z:
                return json.loads(z["names"].tobytes()), json.loads(z["sessions"].tobytes()), z["places"].tolist(), z["bits"], z["at"], z["px"]
        except (OSError, ValueError, KeyError, zipfile.BadZipFile):       # none yet, or one that cannot be read: nothing known, every frame read
            return [], [], [], np.zeros((0, 0), dtype=np.uint8), np.zeros((2, 0), dtype=np.int64), np.zeros((len(PRICED), 0), dtype=np.int64)

    def _table(self, j):
        """A session's frame, read once: (the rows of the tickers in it, ascending; their prices)."""
        if j not in self.tables:
            who, px = _frame(self.size, self.sessions[j], self.starts[j], self.places[j], self.arch)
            rows = np.array([self.row.setdefault(t, len(self.row)) for t in who], dtype=np.int64)
            order = np.argsort(rows, kind="stable")
            self.tables[j] = (rows[order], px[:, order])
        return self.tables[j]

    def at(self, i, j):
        """PRICED of the ticker of row i on session j, as the store's cells."""
        x = self.asked.get((i, j))
        if x is None:
            x = self.known.get((i, j))
            if x is None:
                rows, px = self._table(j)
                x = tuple(px[:, np.searchsorted(rows, i)].tolist())
            self.asked[(i, j)] = x
        return x

    def keep(self):
        """What was read and asked, left for the next build - the prices this one asked, no others."""
        if self.whole and self.asked.keys() == self.known.keys():
            return
        buf = io.BytesIO()
        words = lambda x: np.frombuffer(json.dumps(x).encode("utf-8"), dtype=np.uint8)
        np.savez(buf, names=words(list(self.row)), sessions=words(self.sessions), places=np.array(self.places, dtype=np.int64), bits=np.packbits(self.traded, axis=1),
                 at=np.array(list(self.asked), dtype=np.int64).reshape(-1, 2).T, px=np.array(list(self.asked.values()), dtype=np.int64).reshape(-1, len(PRICED)).T)
        fileio.write_bytes(self.path, buf.getvalue())


class _Prices:
    """A TICKER'S PRICES OF ONE FIELD over the sessions it traded ($), each read when it is asked (_Market.at)."""

    def __init__(self, market, row, jx, field):
        import candle_store as cstore
        self.market, self.row, self.jx, self.k, self.scale = market, row, jx, PRICED.index(field), cstore.SCALES[field]

    def __len__(self):
        return len(self.jx)

    def __getitem__(self, i):
        return self.market.at(self.row, int(self.jx[i]))[self.k] / self.scale

    def tolist(self):
        return [self[i] for i in range(len(self))]


class _Traded(collections.abc.Sequence):
    """THE SESSIONS A TICKER TRADED, as dates: a view of its places among the calendar's (`at`: {date: its place}), no list made."""

    def __init__(self, sessions, at, jx):
        self.sessions, self.at, self.jx = sessions, at, jx

    def __len__(self):
        return len(self.jx)

    def __getitem__(self, i):
        return _Traded(self.sessions, self.at, self.jx[i]) if isinstance(i, slice) else self.sessions[self.jx[i]]

    def _place(self, d):
        j = self.at.get(d)
        k = None if j is None else int(np.searchsorted(self.jx, j))
        return k if k is not None and k < len(self.jx) and self.jx[k] == j else None

    def __contains__(self, d):
        return self._place(d) is not None

    def index(self, d):
        k = self._place(d)
        if k is None:
            raise ValueError("%s: no session of it" % d)
        return k


def _priced(sessions, root, log, holds=lambda *names: True):
    """What every ticker traded: {ticker (dash form): (session indexes, closes $)} - what the identity ledger is asked over, and the split guard's
    evidence - and beside it {ticker: (highs $, lows $)} on the same sessions: what each session traded through, the witness of a position carried across
    a boundary (identity.carried_on) - and the sessions as the store held them before the first was read ({session: the frame it was taken in
    from}: candle_store.market_state) - and the _Market they are read from, to be kept once they were asked. Asked of the whole market's frames, a session by what it is; no
    security's file is opened. Where the archive keeps no whole-market replies of these candles nothing is known (NoWholeMarket). The store's files are brought up
    to the archive's pack first where this process writes the store (holds: paths.holds) - the matrix is laid from them; where it does not, files short of the
    pack are its writer's to lay - paths.Behind."""
    import candle_store as cstore
    import ingest
    t0 = time.time()
    arch, store = ingest.places(root)[:2]
    size = CUT[0]
    if not cstore.market(size, arch):
        raise NoWholeMarket("the archive keeps no whole-market replies of %s candles: what every ticker traded is not known" % XT.words(size))
    if not cstore.market_laid(size, arch, store, lays=holds("store")):
        raise paths.Behind("store", "the store's files do not hold every reply the archive holds: the store's writer has not laid them yet")
    held = dict(cstore.market_state(size, store)["held"])                      # before any frame is read: a session taken in while they are read is one these facts did not see
    lacks = [d for d in sessions if d not in held]
    if lacks:
        raise paths.Behind("store", "the store holds no whole-market reply of %d session(s) the archive names (first: %s)" % (len(lacks), lacks[0]))
    market = _Market(sessions, held, size, arch)
    out, ranges = {}, {}
    for t, i in sorted(market.row.items()):
        jx = np.flatnonzero(market.traded[i])
        if len(jx):
            out[t] = (jx, _Prices(market, i, jx, "c"))
            ranges[t] = (_Prices(market, i, jx, "h"), _Prices(market, i, jx, "l"))
    log(f"  the market read: {len(out)} priced tickers over {len(sessions)} sessions, {len(market.read)} of them from their frames, in {time.time() - t0:.1f}s")
    return out, ranges, held, market


def _earn_moments(ticker, cal):
    """A holder's earnings releases as moments: for each 8-K 2.02 the open of the first session that trades on the news - the session
    after the release when it came after the close (dataset_meta._reaction_anchor), that session when before the open."""
    import dataset_meta as dm
    ef = fact_file(paths.EARN, ticker)
    if not ef.exists():
        return []
    obj = fileio.read_json(ef)
    events = obj.get("events", []) if isinstance(obj, dict) else []
    out = set()
    for ev in events:
        d, amc = dm._reaction_anchor(ev)
        if not d:
            continue
        s, e = XT.stretches(cal, [(d, d)])[0]
        nxt = XT.next_session(cal, e - 1 if amc else s - 1)
        if nxt is not None:
            out.add(int(nxt[0]))
    return sorted(out)


def _said(label, holder, ref, cal):
    """WHAT THE SOURCES SAY OF A SECURITY (the part of its record that moves one company at a time): its reference statement `ref`, its filings and its releases."""
    import dataset_meta as dm
    shares = dm.company_shares(ref.get("weighted_shares"), ref.get("class_shares"))
    return {"name": ref.get("name"), "type": ref.get("type"), "sic": ref.get("sic"), "cik": ref.get("cik"), "shares": float(shares) if shares else None,
            "class_shares": float(ref["class_shares"]) if ref.get("class_shares") else None, "eps": dm._eps_ttm(label) if holder else None, "earn": _earn_moments(label, cal) if holder else []}


STATED = ("name", "type", "sic", "cik", "shares", "class_shares", "eps", "earn")   # a record's fields of _said


def _stated(R, label, holder, began, cal, unsaid):
    """What the sources say of a record R (identity.records), read -> (_said, whether the reference lists it). `unsaid` takes its id where the reference
    says nothing of who holds the ticker."""
    ref = reference.record(label, since=began) if holder else None             # what Polygon said of this security, each fact the newest statement of it (2026-10-19)
    if holder and ref is None:
        unsaid.append(R["id"])
    listed = holder and (ref is None or reference.listed(ref))
    if not holder or ref is None or ref.get("active") is False:                # a security that no longer holds its ticker, or a ticker with no live listing, whose reply is about whoever held it before (AT, Atlantic Power's name on a new ETF): its facts are the ledger's answers, by date; nothing keyed by the ticker is the holder's
        idf = R.get("facts") or {}
        ref = {"name": idf.get("name"), "type": idf.get("type"), "sic": idf.get("sic"), "cik": idf.get("cik"), "weighted_shares": idf.get("wshares"), "class_shares": idf.get("shares")}
    return _said(label, holder, ref, cal), listed


def _unmoved(read, root):
    """THE RECORDS OF THE FACTS THAT STAND WHOSE STATEMENTS STAND (`read`: what this build reads) -> {id: record}: of those that hold their ticker, the ones no
    source's file and no answer of the ledger moved for since those facts read them, the reference having said who they are. None of them where the facts that
    stand are another code's, or what they were built from is not known."""
    try:
        facts, beside = load_facts(), fileio.read_json(reads_path())
    except (FileNotFoundError, ValueError):
        return {}
    what = _moved(facts, {w: read[w] for w in (*_sources(), LEDGER)}, root) if facts.get("code") == _facts_code() else None
    if what is None or beside.get("unsaid") is None:
        return {}
    moved, unsaid = {paths.fact_ticker(n) for names in what.values() for n in names}, set(beside["unsaid"])
    return {r["t"]: r for r in facts["securities"] if r["holder"] and r["stretches"][-1][0] not in moved and r["t"] not in unsaid}


def _coverage(out, prior):
    """The facts' coverage counts over their records; what they say of the reference store's absences and the rejected splits is the full build's."""
    return dict(prior, shares=sum(1 for r in out if r["shares"] is not None), type=sum(1 for r in out if r["type"] is not None), gics=sum(1 for r in out if r["gics"] is not None),
                sic=sum(1 for r in out if r["sic"] is not None), eps=sum(1 for r in out if r["eps"] is not None))


def _write_facts(facts, read, unsaid=None):
    """THE FACTS AS THE NEWEST, UNDER THEIR STAMP, AND WHAT THEY WERE BUILT FROM (`read`: _reads, taken before any of it was read), each atomically.
    THE STAMP IS GIVEN HERE ALONE and says what the facts are: when they were first built, and an id of everything they say - so two that differ
    never share one, and FACTS THAT SAY WHAT THE STANDING ONES SAY ARE THE STANDING ONES: they keep their stamp, whatever names them (the matrix,
    the cubes, a reader's units) has nothing to follow, and only what they were built from is written. `unsaid`: the holders the reference said nothing of (_stated), None where that is not known.
    -> the facts as they stand."""
    location().mkdir(parents=True, exist_ok=True)
    says = hashlib.sha256(json.dumps({k: v for k, v in facts.items() if k != "built"}, sort_keys=True).encode()).hexdigest()[:16]
    try:
        was = load_facts()
    except (FileNotFoundError, ValueError):
        was = None
    if was is not None and was["built"].endswith("~" + says) and facts_file(was["built"]).exists():
        facts = was
    else:
        facts = {"built": time.strftime("%Y-%m-%dT%H:%M:%S") + "~" + says, **{k: v for k, v in facts.items() if k != "built"}}
        for p in (facts_file(facts["built"]), facts_path()):                       # the same facts under their stamp first (the pair a cube built from them names), so the newest never stand without it; stopped after the newest, what stands beside them speaks of others: not known (_moved)
            fileio.write_json(p, facts)
    fileio.write_json(reads_path(), {"facts": facts["built"], "read": read, "unsaid": unsaid})
    return facts


def restate(log=print, root=None):
    """A FACT CACHE MOVED (2026-11-04): one facts.json holds two kinds of fact moving at two rates, a name's candles and identity and what the sources say of it, and a filing about one company ran the
    whole build (every ticker's store read, the identity sync, 24,875 records: 90 s of the 54 rebuilds' 31). Now the records of the tickers that moved are stated again and nothing else is read. A statement
    that came back the same moves no version, so nothing goes cold. -> the records restated; None when it is the whole build's: something else the facts were built from moved too (a split feed's new split is
    in no statement), or a statement says its listing ended or came back (its life's end is read from the store)."""
    t0 = time.time()
    try:
        facts, read, unsaid = load_facts(), _reads(root, settled=True), fileio.read_json(reads_path()).get("unsaid")
    except (FileNotFoundError, ValueError):
        return None
    what = _moved(facts, read, root) if facts.get("code") == _facts_code() else None
    if what is None or not set(what) <= set(_sources()):
        return None
    moved = {paths.fact_ticker(name) for names in what.values() for name in names}
    cal = XT.Calendar.xnys()
    changed = 0
    for rec in facts["securities"]:
        label = rec["stretches"][-1][0]
        if not rec["holder"] or label not in moved:
            continue
        ref = reference.record(label, since=rec["stretches"][-1][1])
        if ref is None or ref.get("active") is False or reference.listed(ref) != (rec["life"][1] is None):
            return None
        said = _said(label, True, ref, cal)
        if any(rec.get(k) != v for k, v in said.items()):
            rec.update(said)
            changed += 1
    if changed:
        facts["coverage"] = _coverage(facts["securities"], facts["coverage"])
    _write_facts(facts, read, unsaid)
    if changed:
        log(f"facts restated: {changed} of {len(moved)} names that moved ({time.time() - t0:.2f}s)")
    return changed


def _across(closes_by, ranges_by, at, feed, fixes):
    """WHAT THE STORE SHOWS ACROSS A BOUNDARY (identity.carried_on's evidence) -> across(ticker, a, b), a and b the ticker's last priced
    session before it and first after: the calendar's sessions missed between them (at: each session's place in the calendar), the price
    across in one unit (the close after over the close before re-based by the feed's or a confirmed ratio, identity.label_factor), and
    whether the first session after traded through the close before in that unit - over the session's candles, the store's one candle of it."""
    import identity as idn

    def k_at(t, d):
        jx = closes_by[t][0] if t in closes_by else np.empty(0, dtype=np.int64)
        k = int(np.searchsorted(jx, at[d]))
        return k if k < len(jx) and jx[k] == at[d] else None

    def across(t, a, b):
        ka, kb = k_at(t, a), k_at(t, b)
        pa = None if ka is None else float(closes_by[t][1][ka])
        pb = None if kb is None else float(closes_by[t][1][kb])
        f = None if pb is None else idn.label_factor(feed, fixes, t, a, b, pa, pb)
        session = [] if kb is None else [(float(ranges_by[t][0][kb]), float(ranges_by[t][1][kb]))]
        return {"missed": at[b] - at[a] - 1, "ratio": None if f is None else pb / (pa * f), "through": None if f is None else idn.traded_through(session, pa * f)}
    return across


def build_facts(root=None, log=print, fetch=None, ident_root=None, fixes=None, progress=None, split_feed=None, holds=lambda *names: True):
    """THE FACTS BUILD: the identity ledger brought current (identity.sync), the records (identity.records), the splits assigned
    (identity.assign_splits, the price guard on the store's closes), the index's membership by the security (sp500_universe.set_over), the reference and
    filing facts - each security's facts by moment, written to facts.json atomically. Raises ingest.StoreIncomplete when the store lacks
    sessions its calendar names, IdentityIncomplete when the ledger could not be completed (the next pass asks again). holds (paths.holds):
    what this process writes - where it does not hold the cache, the identity ledger is read as its holder keeps it and nothing is asked, and a ticker
    it does not reach is paths.Behind; where it does not hold the store, the store's files are read as laid (_priced)."""
    import identity as idn
    import ingest
    import sp500_universe as spu
    cal = XT.Calendar.xnys()
    read = _reads(root, settled=True)                                          # what this build reads, as it stands before any of it is read: what moves while it runs is not what it read
    try:
        sessions = ingest.sessions(root)                                       # complete by construction, or StoreIncomplete
    except ingest.StoreIncomplete as e:
        if holds("archive"):
            raise
        raise paths.Behind("archive", "%s: the archive's writer asks them" % e)   # a session closed and not yet asked is its writer's, never this pass's fault
    at = {d: j for j, d in enumerate(sessions)}
    closes_by, ranges_by, read[SESSIONS], market = _priced(sessions, root, log, holds)
    priced = {t: (_Traded(sessions, at, jx), cl) for t, (jx, cl) in closes_by.items()}
    t0 = time.time()
    asks = holds("cache")                                                      # the ledger asked and kept current where this process holds it; elsewhere read as its holder keeps it
    ledger, id_errors = idn.sync(priced, (fetch or ingest.Polygon()) if asks else None, sessions, root=ident_root, progress=progress, read_only=not asks)
    missing_id = sorted(set(priced) - set(ledger))
    if missing_id and not asks:
        raise paths.Behind("cache", "%s of %d ticker(s) (first: %s): this pass waits on the ledger's holder" % (idn.BEHIND, len(missing_id), ", ".join(missing_id[:5])))
    if missing_id:
        raise IdentityIncomplete(f"{len(missing_id)} ticker(s) without an identity (first: {missing_id[:5]}; source errors: {id_errors[:2]})", missing_id)
    if asks:
        read[LEDGER] = idn.says(ident_root)                                    # what this build asked and wrote, its ledger's one writer, is what it read; where another writes it, what moves while this runs is owed

    fixes = idn.corrections() if fixes is None else fixes
    feed = ingest.split_feed(root) if split_feed is None else split_feed       # THE STORE IS RAW: every split is applied by identity, from the feed the ingest keeps
    records = idn.records(ledger, across=_across(closes_by, ranges_by, at, feed, fixes), fixes=fixes)

    idn.assign_splits(records, feed, fixes, idn.moves_across(sessions, closes_by))   # A SPLIT IS BORN WHEN IT EXECUTES: the store's closes across its day decide it, and a day the store holds no close after holds none
    rej, unpriced = idn.assign_splits.rejected, idn.assign_splits.unpriced
    if rej:
        log(f"  {len(rej)} split record(s) the raw prices did not show, NOT applied (first: " + ", ".join(f"{t} {d} x{1 / f:.3g} vs a move of x{r:.3g}" for t, d, f, r in rej[:5]) + ")")
    if unpriced:
        log(f"  {len(unpriced)} split date(s) with no prices across them, NOT applied (first: " + ", ".join(f"{t} {d}" for t, d, _fs in unpriced[:5]) + ")")
    market.keep()
    log(f"identity: {len(priced)} tickers -> {len(records)} securities ({sum(1 for r in records if not r['holder'])} no longer holding their ticker, "
        f"{sum(1 for r in records if len(r['pieces']) > 1)} joined across a rename, {sum(1 for r in records if r['splits'])} with splits) in {time.time() - t0:.0f}s")

    meta = spu.members_frame().set_index("sym")
    comm = set(COMMODITIES)
    carried, began = {}, {}                                                    # who carried each ticker when, in moments: what the list's rows are resolved through; and the moment each security began to carry the ticker it holds now
    for R in records:
        for pc, span in zip(R["pieces"], XT.stretches(cal, [(pc["from"], pc["to"]) for pc in R["pieces"]])):
            carried.setdefault(pc["ticker"], []).append((span[0], span[1], R["id"]))
            began[R["id"]] = span[0]
    the_set = spu.set_over(carried, cal, number_of={R["id"]: (R.get("facts") or {}).get("cik") for R in records})   # THE SET FOLLOWS THE SECURITY (2026-11-04): membership is a fact about a security at a moment, the list only spells it with a ticker
    session_spans = _spans(sessions)
    out = []
    standing, unsaid = _unmoved(read, root), []
    t0 = time.time()
    for n, R in enumerate(sorted(records, key=lambda r: r["id"])):
        t = R["id"]
        label = R["pieces"][-1]["ticker"]
        holder = R["holder"]
        lo_all = hi_all = None
        for pc in R["pieces"]:
            lo, hi = at[pc["from"]], at[pc["to"]]
            jx, _cl = closes_by.get(pc["ticker"], (np.empty(0, dtype=np.int64), np.empty(0)))
            mine = jx[(jx >= lo) & (jx <= hi)]
            if len(mine):
                lo_all = int(mine[0]) if lo_all is None else min(lo_all, int(mine[0]))
                hi_all = int(mine[-1]) if hi_all is None else max(hi_all, int(mine[-1]))
        if lo_all is None:
            continue                                                           # no priced session: no security in the world
        was = standing.get(t) if holder else None
        if was is not None and was["stretches"][-1][:2] == [label, began[t]]:  # nothing the sources or the ledger say of it moved since the facts that stand read them, and it began to carry its ticker when it did: what was said stands
            said, listed = {k: was[k] for k in STATED}, was["life"][1] is None
        else:
            said, listed = _stated(R, label, holder, began[t], cal, unsaid)
        alive = listed                                                         # THE LIFE IS OPEN TO THE RIGHT WHILE THE REFERENCE LISTS THE SECURITY ON AN EXCHANGE (2026-10-13; 2026-11-04: a move off the exchanges ends it, cash at the last exchange close): the reference record's `active` (the newest statement's: the detail endpoint answered - a delisted name's does not; the ingest re-checks an active name every FACTS_REFRESH_DAYS); a holder the store has no statement for is taken as living; a security whose ticker a later one carries has ended
        split_spans = XT.stretches(cal, [(first, first) for first, _f in R["splits"]])
        out.append({"t": t, "holder": holder, "absorbed": R["absorbed"], **said,
                    "gics": str(meta.at[the_set["written"][t].sym, "GICS Sector"]) if t in the_set["written"] else None,
                    "kind": "commodity" if (holder and label in comm) else "stock",
                    "sec": (R.get("facts") or {}).get("figi"),
                    "stretches": [[pc["ticker"], s, e] for pc, (s, e) in zip(R["pieces"], XT.stretches(cal, [(pc["from"], pc["to"]) for pc in R["pieces"]]))],
                    "split_moments": [[s, float(factor)] for (s, _e), (_first, factor) in zip(split_spans, R["splits"]) if factor != 1.0],
                    "sp": [[max(a, session_spans[lo_all][0]), session_spans[hi_all][1] if b is None else min(b, session_spans[hi_all][1])] for a, b in the_set["runs"].get(t, ()) if a <= session_spans[hi_all][1] and (b is None or b >= session_spans[lo_all][0])],
                    "life": [session_spans[lo_all][0], None if alive else session_spans[hi_all][1]]})
        if n % 4000 == 0:
            log(f"  {n}/{len(records)} ({time.time() - t0:.0f}s)")
    facts = {"code": _facts_code(), "through": sessions[-1], "sessions_n": len(sessions),
             "span": [session_spans[0][0], session_spans[-1][1]],              # the stretch of moments the facts cover: the trading days priced in the store
             "coverage": _coverage(out, {"missing_ref": len(unsaid), "splits_rejected": [[t, d, f, r] for t, d, f, r in rej], "splits_unpriced": [[t, d, fs] for t, d, fs in unpriced], "set_unresolved": the_set["unresolved"], "set_unheld": the_set["unheld"], "set_other_number": the_set["other_number"]}),
             "securities": out}
    facts = _write_facts(facts, read, unsaid)
    log(f"the facts of {facts['built']}: {len(out)} securities through {sessions[-1]} (ref missing {len(unsaid)}, shares {facts['coverage']['shares']}, gics {facts['coverage']['gics']}, eps {facts['coverage']['eps']})")
    return facts


def load_facts(built=None):
    """The newest facts (facts.json), or the facts of a stamp (the ones a cube was built from)."""
    return fileio.read_json(facts_file(built) if built else facts_path())


# ---------------------------------------------------------------- the matrix --------------------------------------------------------
def _cells_of(name, size, a, b, parts, world):
    """THE ONE READ A CUBE'S CELLS COME FROM: the name's candles through the one accessor, read through the RECORDS of the world handed in
    (its securities' tickers, splits and lives) and nothing it holds. A ROW LAID AGAIN IS READ FROM THE STORE, NEVER FROM THE CUBE IT IS
    LAID INTO: every record the accessor reads asks the world it is read through for the cells it holds (world.held_rows - a reader's
    record walked by an execution), so a world with cells answered the laying with the row it was replacing; a world of records alone
    holds no cube at any size (_holder), so no record, memo or window can answer a laying with cells. -> (the columns, what they were read
    from: candles.read_reading's (k0, firsts, ids), one identity per trading day, kept beside the cells - _Reading)."""
    import candles
    return candles.read_reading(name, size, a, b, parts, {"by_t": world["by_t"]})


def lay(slot_starts, starts, cols, cube_row, fields=FIELDS):
    """Place a security's candles (columns from the one accessor: start, FIELDS) on the slots: each candle on the slot it begins at. A
    candle beginning at no slot is refused, naming it (the accessor's candles are the cut's slots). Returns (first, last) slot indexes,
    None when there are no candles."""
    if not len(starts):
        return None
    j = np.searchsorted(slot_starts, starts)
    if j.max() >= len(slot_starts) or not np.array_equal(slot_starts[j], starts):
        k = int(np.flatnonzero((j >= len(slot_starts)) | (slot_starts[np.minimum(j, len(slot_starts) - 1)] != starts))[0])
        raise ValueError("a candle beginning at %s lies on no slot of the matrix" % XT.wall(int(starts[k]), True))
    for f_i, f in enumerate(fields):
        cube_row[j, f_i] = cols[f]
    return int(j[0]), int(j[-1])


DIGEST_PIECE = 1 << 20                                   # bytes of cells hashed at once: the digests' working memory is a few times this, whatever the block's names, slots and fields


def _digests(cells, starts, fields, piece=DIGEST_PIECE):
    """THE CELLS' DIGESTS (2026-11-04, what a kept derivation is keyed by): cells (name x slot x field, float64) over the slots beginning at `starts` ->
    name x slot x 2, uint64: for each name and slot a digest of every number of its candles from the block's first slot through that slot.
    What a derivation read is the candles themselves, so nothing needs to list the causes that could move them: a split, a ticker's owner, a logged
    fix and a cube laid again all change the cells or leave the identity alone. Each slot adds a mix of its numbers, its fields and its moment
    to a running sum (wrapping, two lanes), so: a digest through slot k depends only on the cells up to k, whatever is laid after; the same
    cells on the same moments give the same digest in any file; a block continues a row by adding the digest it continues from; and the difference
    of two digests of a row is the identity of the stretch between them, a window's key at no cost. The same numbers on other moments, or the same
    number moved to another field, read as different; every NaN reads as one.
    HASHED IN PIECES of at most `piece` bytes of cells (2026-12-18, a block of 108 names x 874860 slots asked 4.93 GiB for one temporary): the rows are
    independent and a row continues across pieces by that same sum, so the working memory is a few pieces whatever the block's size, the output aside,
    and the digests are the ones hashed whole, bit for bit. A piece holds as many whole rows as fit, or a part of one row."""
    cells = np.asarray(cells)
    n, m, nf = cells.shape
    at_all = np.asarray(starts, dtype=np.int64).astype(np.uint64)
    lanes = [(np.array([int.from_bytes(hashlib.sha256(("%d|%s" % (lane, f)).encode()).digest()[:8], "little") | 1 for f in fields], dtype=np.uint64), np.uint64(gamma))
             for lane, gamma in enumerate((0x9E3779B97F4A7C15, 0xD1B54A32D192ED03))]
    out = np.empty((n, m, 2), dtype=np.uint64)
    room = max(1, int(piece) // (8 * max(1, nf)))                                 # the slots of one name one piece holds
    rows = min(max(1, n), max(1, room // max(1, m)))                              # names a piece holds: as many whole rows as fit, else one
    span = max(1, room // rows)                                                   # ... and its slots: the whole row, or a part of it
    for j0 in range(0, m, span):                                                  # the slots outer: each slot's moment mixed once, a row's pieces in order
        j1 = min(m, j0 + span)
        zs = []
        for keys, gamma in lanes:
            z = at_all[j0:j1] + gamma
            z = (z ^ (z >> np.uint64(30))) * np.uint64(0xBF58476D1CE4E5B9)
            z = (z ^ (z >> np.uint64(27))) * np.uint64(0x94D049BB133111EB)
            zs.append((z ^ (z >> np.uint64(31))) | np.uint64(1))
        for r0 in range(0, n, rows):
            r1 = min(n, r0 + rows)
            a = np.asarray(cells[r0:r1, j0:j1], dtype=np.float64)
            bits = a.view(np.uint64).copy()
            bits[np.isnan(a)] = 0x7FF8000000000000
            bits ^= bits >> np.uint64(29)
            for lane, ((keys, gamma), z) in enumerate(zip(lanes, zs)):
                mix = (bits * keys).sum(axis=2, dtype=np.uint64)
                np.cumsum((mix ^ (mix >> np.uint64(32))) * z, axis=1, dtype=np.uint64, out=out[r0:r1, j0:j1, lane])
                if j0:
                    out[r0:r1, j0:j1, lane] += out[r0:r1, j0 - 1:j0, lane]           # the row continued from the digest of the slot before the piece
    return out


def _digest_file(cube_path):
    """The file beside a cube holding its cells' digests."""
    return Path(cube_path).with_suffix(".cells")


DIGEST_HEAD = 32                                         # bytes at the front of a digest file: the lay it belongs to


def _digest_head(cube_path):
    """What a digest file opens with: its cube's own file name hashed. A cube's name is its lay's (a new lay is a new file, MAPPED FILE = NEW VERSION), so a digest file and a cube from different lays cannot be paired."""
    return hashlib.blake2b(Path(cube_path).name.encode("utf-8"), digest_size=DIGEST_HEAD).digest()


def _digest_map(cube_path, shape, mode="r"):
    """A cube's digests mapped (name x slot x 2, uint64), past their head. Read: None when no such file stands or its head names another lay - a reader then hashes what it reads (cells_id).
    "w+": a new file, its head written."""
    p = _digest_file(cube_path)
    at = (int(shape[0]), int(shape[1]), 2)
    if mode != "w+":
        try:
            with open(p, "rb") as f:
                head = f.read(DIGEST_HEAD)
        except FileNotFoundError:
            return None
        if head != _digest_head(cube_path):
            return None
    mapped = np.memmap(p, dtype=np.uint64, mode=mode, offset=DIGEST_HEAD, shape=at)
    if mode == "w+":
        with open(p, "r+b") as f:
            f.write(_digest_head(cube_path))
    return mapped


MIXED = int.from_bytes(hashlib.blake2b(b"a trading day laid from two reads", digest_size=8).digest(), "little", signed=True)   # a day whose cells came from two reads that differ: equal to no reading, so the next pass reads it again
READ_HEAD = DIGEST_HEAD + 16                             # bytes at the front of a reading file: the lay it belongs to, then its rows and trading days (int64 x 2)


def _reading_file(cube_path):
    """The file beside a cube holding what each row read: one identity per trading day (candles.read_reading)."""
    return Path(cube_path).with_suffix(".read")


class _Reading:
    """WHAT EACH ROW READ, BESIDE ITS CELLS (the keeper's alone: no reader maps it): for each row and each trading day from the json's
    read_from (a calendar index, the first day a whole row's read reads) the identity of what its cells were read from - the one accessor's
    read_reading, written with the cells, before the row is listed as laid. Made wider in a new file, what it held copied in, when a read
    reaches past the days it has room for; a file whose head names another lay is none (the cube is another format: laid anew)."""

    def __init__(self, cube_path, rows, new=False):
        self.p, self.head, self.rows, self.mm = _reading_file(cube_path), _digest_head(cube_path), int(rows), None
        if new:
            self._make(0)
            return
        try:
            with open(self.p, "rb") as f:
                got = f.read(READ_HEAD)
        except FileNotFoundError:
            got = b""
        if len(got) != READ_HEAD or got[:DIGEST_HEAD] != self.head:
            raise ValueError("%s: no reading of this lay beside its cells" % Path(cube_path).name)
        shape = tuple(int(x) for x in np.frombuffer(got[DIGEST_HEAD:], dtype=np.int64))
        self.mm = np.memmap(self.p, dtype=np.int64, mode="r+", offset=READ_HEAD, shape=shape)

    def _make(self, width):
        old = None if self.mm is None else np.array(self.mm)
        self.mm = None
        tmp = self.p.with_name(self.p.name + ".%d.tmp" % os.getpid())
        with open(tmp, "wb") as f:
            f.write(self.head + np.array([self.rows, width], dtype=np.int64).tobytes())
            f.truncate(READ_HEAD + self.rows * width * 8)
        mm = np.memmap(tmp, dtype=np.int64, mode="r+", offset=READ_HEAD, shape=(self.rows, width))
        mm[:] = MIXED
        if old is not None:
            mm[:old.shape[0], :old.shape[1]] = old
        mm.flush()
        del mm
        fileio.replace(tmp, self.p)
        self.mm = np.memmap(self.p, dtype=np.int64, mode="r+", offset=READ_HEAD, shape=(self.rows, width))

    def get(self, r, c0, n):
        """Row r's identities of n days from column c0; MIXED past what it holds."""
        out = np.full(n, MIXED, dtype=np.int64)
        w = self.mm.shape[1]
        if c0 < w:
            out[:min(n, w - c0)] = self.mm[r, c0:min(c0 + n, w)]
        return out

    def put(self, r, c0, ids):
        if c0 + len(ids) > self.mm.shape[1]:
            self._make(c0 + len(ids) + max(64, (c0 + len(ids)) // ROOM))
        self.mm[r, c0:c0 + len(ids)] = ids

    def flush(self):
        self.mm.flush()

    def close(self):
        self.mm.flush()
        self.mm = None


def _remember(rm, r, rd, base, starts, jlo):
    """ROW r READ `rd` (candles.read_reading's (k0, firsts, ids)) INTO ITS CELLS FROM SLOT jlo: its reading written for those days. A read
    begun inside a trading day whose earlier cells the row already holds (a slot before jlo begins in that day) keeps that day's identity
    only where the two reads agree; else MIXED, read again by the next pass."""
    k0, firsts, ids = rd
    ids = np.array(ids, dtype=np.int64)
    if len(ids) and jlo > 0 and int(starts[jlo - 1]) >= int(firsts[0]) and rm.get(r, k0 - base, 1)[0] != ids[0]:
        ids[0] = MIXED
    rm.put(r, k0 - base, ids)


def _to_read_again(rows, rm, base, size, a, b, world, ends, look):
    """WHAT TO READ AGAIN, ONE ANSWER FOR THE MATRIX AND THE UNIVERSES' CUBES: for each (name, its row) laid over [a, b), what it read
    (its reading) against what the one accessor reads there now (candles.reading: the store's tables, no row) - {name: the slot holding
    the first trading day whose identities differ, either way: a session it read that the store no longer answers, one the store answers
    that it never read, a session answered otherwise}. Nothing moved, nothing answered and no row of any file read; A LOOK COSTS WHAT MOVED: by one
    look at the store (`look`, candle_store.Look) a name whose files, packs and tickers stand is asked no reading again (candles.reading_moved)."""
    import candles
    out = {}
    if b <= a:
        return out
    by_t = {"by_t": world["by_t"]}
    for t, r in rows:
        at = candles.reading_moved(t, size, a, b, by_t, lambda k0, n: rm.get(r, k0 - base, n), look)
        if at is not None:
            out[t] = int(np.searchsorted(ends, at, side="right"))
    return out


def cube_inputs(facts):
    """WHAT A CUBE IS LAID FROM, IN THE FACTS (2026-10-19): the facts' span, and each security's id, whether it holds its ticker, its
    tickers over time, its splits and its life - what a read of its candles needs (candles.store_records: the tickers it is asked by, the
    splits applied; candles.label_stretches: a life that ended ends its labels, 2026-11-10) and nothing else. Its name, type, share count,
    sector, filings and memberships lay no cell."""
    return {"span": list(facts["span"]), "securities": [[f["t"], bool(f["holder"]), f["stretches"], f["split_moments"], f["life"]] for f in facts["securities"]]}


def build_matrix(size="1D", set_name=SET, parts=EVERY_PART, log=print, progress=None):
    """THE MATRIX BUILD: every security of the newest facts at `size` over the facts' span, each read through the one accessor and laid on the slots of the one cut. CONTINUED IN PLACE (2026-11-04,
    keep_cube's law: one new session wrote a whole new 3 GB cube, 354-1473 s of the worker's core, and every derivation went cold): the slots new since the json listed them are laid for
    every row, the cube's digests with them; a row is laid again whole only when its own inputs moved (a split, a ticker's stretch); a row whose reading (each trading day's identity of what its cells were read from, kept beside them: _Reading) differs from what the store answers now (_to_read_again) is read again from the first slot that differs; a name new to the
    facts takes a free row; and the json, read whole by every reader and naming what they may read, is replaced last. Newer facts that move nothing a cell holds (a share count, a name) only
    pair the cube with them: nothing read, the same file, a new json. A CUBE IS LAID AGAIN - A NEW FILE, its room for the names and slots to come - only when the code that decides a cell changed
    (_cube_code), the calendar's slots moved under the ones it has, or the room ran out. THE SLOTS END WHERE THE RECORDS REACH (2026-11-07,
    _laid_end): the facts' span through the last candle every security's records have seen through - a candle the data has not been seen
    through is not laid; when that reach steps back (a slot the json lists no longer reached) the json lists the slots before it, in place.
    A LAID CELL RESTATED IS SAID (restating): a row laid again or read again, a reach stepped back, a cube laid anew over the one that served,
    or newer facts paired - never the slots only added."""
    with restating(matrix_json(size, set_name)) as R:
        return _build_matrix(size, set_name, parts, log, progress, R)


def _build_matrix(size, set_name, parts, log, progress, R):
    import candle_store as cs
    look, held = cs.Look(), _sessions_held()                                    # the store as this build finds it, before anything of it is read
    import dataset_query as dq
    cal = XT.Calendar.xnys()
    facts = load_facts()
    inputs = _inputs_of(facts)
    code = _cube_code()
    json_p = matrix_json(size, set_name)
    cur = fileio.read_json(json_p) if json_p.exists() else None
    ident = dq.identity_of(cube_inputs(facts))                                 # read through the inputs it is laid from, never the world now loaded (2026-10-16: a security listed since was unknown to it)
    a, b = int(facts["span"][0]), _laid_end(facts, ident, size, parts, look)
    slots = XT.slots(cal, a, b, size, parts)
    starts = np.array([s_ for s_, _e in slots], dtype=np.int64)
    ends = np.array([e_ for _s, e_ in slots], dtype=np.int64)
    secs = facts["securities"]
    m = len(slots)
    why = None
    if cur is None or not (json_p.parent / cur["file"]).exists():
        why = "no cube yet"
    elif cur.get("laid_from", {}).get("code") != code:
        why = "the builder changed"
    elif cur["starts"][:m] != starts[:len(cur["starts"])].tolist() or cur["ends"][:m] != ends[:len(cur["ends"])].tolist():   # the slots both list must agree; fewer now (the reach stepped back) are a prefix
        why = "the calendar's slots moved"
    elif m > cur["shape"][1]:
        why = "its slots are full"
    elif len(cur["ids"]) + sum(1 for f in secs if f["t"] not in cur["laid"]) > cur["shape"][0]:
        why = "its rows are full"
    t_start = time.time()
    if cur is not None:
        cur = dict(cur, sessions=_sessions_laid(held, ends))                   # what its cells say once this lay ends: the sessions as they stood before it read one
    if why is None:
        return _continue_matrix(cur, json_p, facts, inputs, ident, b, starts, ends, parts, log, progress, R, look)
    n = len(secs)
    log(f"the matrix of {set_name} at {size}: {why} - laying {n} securities x {m} slots ({XT.wall(a)} .. {XT.wall(b)})")
    cube = np.full((n, m, len(FIELDS)), np.nan, dtype=np.float64)
    first = np.full(n, -1, dtype=np.int64)
    last = np.full(n, -1, dtype=np.int64)
    digests = np.empty((n, m, 2), dtype=np.uint64)
    reads = []
    for i, f in enumerate(secs):
        cols, rd = _cells_of(f["t"], size, a, b, parts, ident)
        reads.append(rd)
        fl = lay(starts, cols["start"], cols, cube[i])
        if fl is not None:
            first[i], last[i] = fl
        digests[i] = _digests(cube[i][None], starts, FIELDS)[0]
        if i % 2000 == 0:
            log(f"  {i}/{n} ({time.time() - t_start:.0f}s)")
            if progress is not None:
                progress(i, n)
    keep = first >= 0
    ids_kept = [f["t"] for f, k in zip(secs, keep) if k]
    json_p.parent.mkdir(parents=True, exist_ok=True)
    built = time.strftime("%Y-%m-%dT%H:%M:%S")
    cube_p = json_p.parent / (set_name + "~" + built.replace("-", "").replace(":", "") + ".bin")   # A NEW FILE EACH LAY: nothing maps it yet, so its name is its own; the json names it
    n_ = 0
    while cube_p.exists():                                                     # two lays in a second: the second named apart
        n_ += 1
        cube_p = cube_p.with_name(cube_p.stem.split("-")[0] + "-%d.bin" % n_)
    laid_n = len(ids_kept)
    room = (laid_n + max(64, laid_n // ROOM), m + max(64, m // ROOM), len(FIELDS))   # room for names that join and slots that land (a cell past the slots the json lists is never read)
    out_c = np.memmap(cube_p, dtype=np.float64, mode="w+", shape=room)
    out_c[:laid_n, :m] = cube[keep]
    out_c.flush()
    del out_c
    out_d = _digest_map(cube_p, room, "w+")
    out_d[:laid_n, :m] = digests[keep]
    out_d.flush()
    del out_d
    base = reads[0][0] if reads else 0                                         # every row read whole from the span's start: one first trading day
    rm = _Reading(cube_p, room[0], new=True)
    for r_, i in enumerate(np.flatnonzero(keep)):
        _remember(rm, r_, reads[i], base, starts, 0)
    rm.close()
    if cur is not None:
        R.began()                                                              # the cube laid anew over the one that served: readers move to it with the json
    fileio.write_json(json_p, {"size": size, "set": set_name, "parts": list(parts), "shape": list(room), "ids": ids_kept, "starts": starts.tolist(), "ends": ends.tolist(), "first": first[keep].tolist(), "last": last[keep].tolist(),
                               "file": cube_p.name, "facts_built": facts["built"], "built": built, "laid_from": {"code": code}, "sessions": _sessions_laid(held, ends), "read_from": int(base), "laid": {t: inputs[t] for t in ids_kept}})   # the json is read whole, never mapped: replaced under its readers
    gone = sweep_cubes(json_p)
    log(f"wrote {json_p.parent.name}/{cube_p.name} ({np.prod(room) * 8 / 1e9:.2f} GB: {laid_n} securities x {m} slots, room for {room[0] - laid_n} and {room[1] - m}) in {time.time() - t_start:.0f}s" + (f"; swept {', '.join(gone)}" if gone else ""))
    return {"securities": laid_n, "slots": m, "bytes": int(np.prod(room)) * 8, "laid": why}


def _laid_end(facts, ident, size, parts, look=None):
    """WHERE A MATRIX'S SLOTS END (2026-11-07, the world lays only the candles its records reach): the facts' span, through the end of the last
    candle of `size` every one of its securities' records has been seen through (candles.reached_through, read by the facts' own records)."""
    import candles
    return min(int(facts["span"][1]), candles.reached_through(size, [f["t"] for f in facts["securities"]], ident, parts, look))


def _continue_matrix(cur, json_p, facts, inputs, ident, b, starts, ends, parts, log, progress, R, look):
    """The cube on disk brought up to the facts, in place (see build_matrix), the json last; its slots through b. -> what it did."""
    size = cur["size"]
    m_old, m = len(cur["starts"]), len(starts)
    laid = dict(cur["laid"])
    row_of = {t: i for i, t in enumerate(cur["ids"])}
    again = {f["t"] for f in facts["securities"] if f["t"] in row_of and laid[f["t"]] != inputs[f["t"]]}
    joined = [f["t"] for f in facts["securities"] if f["t"] not in row_of]
    a = int(facts["span"][0])
    file_ = json_p.parent / cur["file"]
    shape = tuple(cur["shape"])
    base = int(cur["read_from"])
    rm = _Reading(file_, shape[0])
    stood = min(m_old, m)                                                      # THE STRETCH EVERY ROW WAS LAID OVER AND STILL LISTS: what it read there against what the store answers now
    moved = {t: j for t, j in _to_read_again([(f["t"], row_of[f["t"]]) for f in facts["securities"] if f["t"] in row_of and f["t"] not in again], rm, base, size, a,
                                             int(cur["ends"][stood - 1]) if stood else a, ident, ends, look).items() if j < stood}
    t_start = time.time()
    if again or moved or m < m_old or cur.get("facts_built") != facts["built"]:
        R.began()                                                              # a laid cell restated: a row laid or read again, the reach stepped back, or the facts its units come from
    if m == m_old and not again and not joined and not moved:
        rm.close()
        fileio.write_json(json_p, dict(cur, facts_built=facts["built"], paired=time.strftime("%Y-%m-%dT%H:%M:%S")))
        log(f"the matrix of {cur['set']} at {size}: nothing it holds moved ({cur['file']}, laid {cur['built']}) - paired with the facts of {facts['built']}")
        return {"securities": len(cur["ids"]), "slots": m, "bytes": 0, "paired": cur["file"]}
    cube = np.memmap(file_, dtype=np.float64, mode="r+", shape=shape)
    digests = _digest_map(file_, shape, "r+")
    ids, first, last = list(cur["ids"]), list(cur["first"]), list(cur["last"])
    done = {"continued": 0, "moved": 0, "again": 0, "joined": 0, "stepped_back": 0}
    for r in range(len(ids) if m < m_old else 0):                            # THE REACH STEPPED BACK: the slots past it are no longer listed - a row whose candles reached into them ends where its cells before them end
        if last[r] >= m:
            kept_ = np.flatnonzero(np.isfinite(cube[r, :m, :]).any(axis=1))
            first[r], last[r] = (int(kept_[0]), int(kept_[-1])) if len(kept_) else (-1, -1)
            done["stepped_back"] += 1

    def whole(t, r):                                                           # a row laid from its first candle; one with no candle at all is no row
        cols, rd = _cells_of(t, size, a, b, parts, ident)
        block = np.full((m, len(FIELDS)), np.nan)
        fl = lay(starts, cols["start"], cols, block)
        if fl is None and r is None:
            return None
        r = len(ids) if r is None else r
        cube[r, :m, :] = block
        digests[r, :m] = _digests(block[None], starts, FIELDS)[0]
        _remember(rm, r, rd, base, starts, 0)
        if r == len(ids):
            ids.append(t)
            first.append(-1)
            last.append(-1)
        first[r], last[r] = fl if fl is not None else (-1, -1)
        laid[t] = inputs[t]
        return r
    in_facts = {f["t"] for f in facts["securities"]}
    order = cur["ids"]
    for k, t in enumerate(order):
        r = row_of[t]
        if t in again:
            whole(t, r)
            done["again"] += 1
        elif t in moved or m > m_old:
            lo = moved.get(t, m_old)
            block = np.full((m - lo, len(FIELDS)), np.nan)
            fl = None
            if t in in_facts:                                                  # a security the facts no longer hold has no candle to come: nothing is read for it
                cols, rd = _cells_of(t, size, int(starts[lo]), b, parts, ident)
                _remember(rm, r, rd, base, starts, lo)
                on = cols["start"] >= starts[lo]                               # the accessor answers every candle overlapping the stretch; the row holds those begun in it
                if not on.all():
                    cols = {kk: v[on] for kk, v in cols.items()}
                fl = lay(starts[lo:], cols["start"], cols, block)
            cube[r, lo:m, :] = block
            digests[r, lo:m] = _digests(block[None], starts[lo:], FIELDS)[0] + (digests[r, lo - 1] if lo else np.uint64(0))
            if fl is not None:
                last[r] = lo + fl[1]
                first[r] = lo + fl[0] if (first[r] < 0 or first[r] >= lo) else first[r]
            elif last[r] >= lo:                                                # a revision took away every candle it held from there on
                kept_ = np.flatnonzero(np.isfinite(cube[r, :lo, :]).any(axis=1))
                first[r], last[r] = (int(kept_[0]), int(kept_[-1])) if len(kept_) else (-1, -1)
            done["moved" if t in moved else "continued"] += 1
        if k % 2000 == 0:
            log(f"  {k}/{len(order)} ({time.time() - t_start:.0f}s)")
            if progress is not None:
                progress(k, len(order))
    for t in joined:
        if whole(t, None) is not None:
            done["joined"] += 1
    cube.flush()
    digests.flush()
    rm.close()
    del cube, digests
    fileio.write_json(json_p, dict(cur, ids=ids, first=first, last=last, starts=starts.tolist(), ends=ends.tolist(), facts_built=facts["built"], laid=laid, brought=time.strftime("%Y-%m-%dT%H:%M:%S")))
    again_from = sorted(moved.values())                                        # THE DEPTH OF A CORRECTION: each row read again in place, from the slot its reading first differs at
    depth = (f" ({sum(stood - j for j in again_from)} laid slots read again, the earliest from {XT.wall(int(starts[again_from[0]]))})" if again_from else "")
    log(f"the matrix of {cur['set']} at {size}: continued in place ({cur['file']}): {done['continued']} rows through {m} slots, {done['moved']} rewritten{depth}, {done['again']} laid again, "
        f"{done['joined']} joined, {done['stepped_back']} ended where the reach stepped back, in {time.time() - t_start:.0f}s")
    return dict(done, securities=len(ids), slots=m, bytes=0, continued_in=cur["file"])


def load_matrix(size, set_name=SET):
    """The kept matrix: its json and the cube memory-mapped (read only). {size, set, ids, row (id -> row), starts, ends, first, last, cube,
    facts_built, built}."""
    json_p = matrix_json(size, set_name)
    j = fileio.read_json(json_p)
    try:
        cube = np.memmap(json_p.parent / j["file"], dtype=np.float64, mode="r", shape=tuple(j["shape"]))
    except FileNotFoundError:                                                   # a build landed between the json read and the map, and swept the cube the old json named: the new json's cube
        j = fileio.read_json(json_p)
        cube = np.memmap(json_p.parent / j["file"], dtype=np.float64, mode="r", shape=tuple(j["shape"]))
    return {"size": j["size"], "set": j["set"], "ids": j["ids"], "row": {t: i for i, t in enumerate(j["ids"])},
            "starts": np.array(j["starts"], dtype=np.int64), "ends": np.array(j["ends"], dtype=np.int64),
            "first": np.array(j["first"], dtype=np.int64), "last": np.array(j["last"], dtype=np.int64),
            "cube": cube, "digests": _digest_map(json_p.parent / j["file"], j["shape"]), "file": j["file"], "facts_built": j["facts_built"], "built": j["built"]}


# ---------------------------------------------------------------- A SET AT A SIZE OVER A STRETCH (the world program's step 2, 2026-10-13)
from memo import Memo

KEPT_BUDGET = 2 * 1024 ** 3                              # bytes of the matrices kept in memory (a view's cube is the kept cube's, never counted)
_KEPT = Memo(budget=KEPT_BUDGET, weigh=lambda M: M.nbytes)   # the matrices built or viewed so far, newest last: key -> Matrix (A VALUE KEPT IN MEMORY, memo.py: the request threads share it; A MEMO OF ARRAYS IS BOUNDED BY THEIR BYTES ALONE - a count evicted a stack's own matrices)


class Matrix:
    """A SET AT A SIZE OVER A STRETCH [a, b): the set's securities (members on any trading day the stretch touches, or the names asked)
    x THE SLOTS OF THE ONE CUT over it - each cell what the one accessor returns (real units, every known split applied; NaN = no
    candle); `member` (name x slot: in the set on the slot's trading day - the S&P stretches, the liquidity floor, a curated list, the
    one membership dq.umask decides, read by the trading day each slot lies in; a named list: the security's own cells); `kept` (each
    slot's trading day as an index into the kept 1D matrix). The world set at the kept size is a VIEW of the kept cube (no copy), and so
    is any ask the universes' cube at its size holds whole (2026-11-03: `cols` its slots among the cube's); any other (set, size, stretch)
    is built through the accessor and kept in memory. A measure reads `vals(field, j0, j1)`: name x
    slot, NaN outside the matrix and, masked, outside membership - the same read at every size."""

    def __init__(self, kind, floor, size, parts, a, b, ids, starts, ends, fields, cube, rows, off, member, kept, view, cols=None, digests=None, units=None):
        self.kind, self.floor, self.size, self.parts, self.a, self.b = kind, floor, size, parts, a, b
        self._units = units                                                       # a view's cube's units at now (Units): its cells leave the cube through as_known
        self._digests, self._hashed = digests, {}                                # the cube's digests when this is a view of one; what cells_id hashed itself otherwise
        self.ids, self.row = ids, {t: i for i, t in enumerate(ids)}
        self.starts, self.ends, self.fields = starts, ends, fields
        self._cube, self._rows, self._off, self._cols = cube, rows, off, cols   # cols: each slot's index in the cube (a view of the universes' cube: its slots among the cube's); None: the slots off .. off + m
        self.member, self.kept, self.view = member, kept, view

    @property
    def n(self):
        return len(self.ids)

    @property
    def m(self):
        return len(self.starts)

    def slots(self, a, b):
        """THE SLOTS A MEASURE READS over [a, b): begun at or after a and ENDED by b - a candle is a fact once it has ended, so a stretch
        ending inside a candle does not hold it - and, when b lies inside the slot under way at the clock (its end ahead of now), that
        slot too: what it holds so far (the feed's tail, the live row). (j0, j1)."""
        a, b = int(a), int(b)
        j0 = int(np.searchsorted(self.starts, a, side="left"))
        j1 = int(np.searchsorted(self.ends, b, side="right"))
        if j1 < self.m and self.starts[j1] < b:
            j1 += 1                                                             # the candle the stretch ends in, as it stands there (built cut at b: world.matrix splits a stretch at that candle's start)
        return j0, max(j0, j1)

    def before(self, t):
        """The index of the last slot ended by the moment t (or the one under way at the clock that t lies in): the candle a measure as
        of t stands on; -1 before the first."""
        return self.slots(int(self.starts[0]) if self.m else 0, int(t))[1] - 1

    def vals(self, field, j0, j1, masked=True):
        """name x slot over [j0, j1) in real units: NaN where no candle, outside the matrix, and - masked - outside membership."""
        fi = self.fields.index(field)
        out = np.full((self.n, max(0, j1 - j0)), np.nan)
        s, e = max(0, j0), min(self.m, j1)
        if e > s:
            if self._cols is not None:
                blk = self._cube[self._rows[:, None], self._cols[None, s:e], fi]
            else:
                blk = self._cube[:, self._off + s:self._off + e, fi] if self._rows is None else self._cube[self._rows, self._off + s:self._off + e, fi]
            blk = np.array(blk, dtype=np.float64)
            if self._units is not None:
                blk = as_known(blk, field, self._units.of(np.arange(self.n) if self._rows is None else self._rows))
            if masked:
                blk = np.where(self.member[:, s:e], blk, np.nan)
            out[:, s - j0:e - j0] = blk
        return out

    def col(self, field, j, masked=True):
        return self.vals(field, j, j + 1, masked)[:, 0]

    def take(self, idx):
        """The same candles for the names at the indexes `idx`: a view of the same cells, nothing copied. Its identity is those names' own (read_ids)."""
        idx = np.asarray(idx, dtype=np.int64)
        rows = idx if self._rows is None else self._rows[idx]
        return Matrix(self.kind, self.floor, self.size, self.parts, self.a, self.b, [self.ids[int(i)] for i in idx], self.starts, self.ends, self.fields, self._cube, rows, self._off,
                      self.member[idx], self.kept, self.view, self._cols, self._digests, self._units)

    @property
    def nbytes(self):
        """What the matrix holds in memory: its cube when built (a view's is the kept cube's), its own arrays, its names' index."""
        own = sum(int(x.nbytes) for x in (self.starts, self.ends, self.member, self.kept, self._rows, self._cols) if isinstance(x, np.ndarray))
        return own + (0 if self.view else int(self._cube.nbytes)) + sys.getsizeof(self.ids) + sys.getsizeof(self.row)


class Joined(Matrix):
    """A MATRIX OVER A STRETCH REACHING PAST THE KEPT CUBE'S END, read as one (2026-10-13, after the live row rebuilt a set's whole
    stretch through the accessor on every tick): `left` the settled stretch up to the kept end (kept under its own key - a view at the
    kept size, built once at any other), `right` the stretch from there to the ask's end (the slot under way: built for the ask, the
    feed's tail). THE NAMES ARE THE WHOLE STRETCH'S (2026-12-15: three names joined the S&P 500 on the day a ranking's moment stood in, the tail
    alone held them, and the ranking's reading had no value and no reason for them - a 500): the settled stretch's, then those of the tail it
    lacks, as the set over [a, b) is every name in it on any trading day the stretch touches. A name reads NaN, out of the set, in the piece
    that lacks it. Nothing is copied but the slot arrays and the membership."""

    def __init__(self, left, right):
        self.left, self.right = left, right
        self.kind, self.floor, self.size, self.parts, self.a, self.b = left.kind, left.floor, left.size, left.parts, left.a, right.b
        self.ids = list(left.ids) + [t for t in right.ids if t not in left.row]
        self.row, self.fields = {t: i for i, t in enumerate(self.ids)}, left.fields
        self.starts = np.concatenate([np.asarray(left.starts, dtype=np.int64), np.asarray(right.starts, dtype=np.int64)])
        self.ends = np.concatenate([np.asarray(left.ends, dtype=np.int64), np.asarray(right.ends, dtype=np.int64)])
        self.kept = np.concatenate([np.asarray(left.kept, dtype=np.int64), np.asarray(right.kept, dtype=np.int64)])
        self._lmap = np.array([left.row.get(t, -1) for t in self.ids], dtype=np.int64)    # each name's row in the settled piece (-1: none)
        self._rmap = np.array([right.row.get(t, -1) for t in self.ids], dtype=np.int64)   # each name's row in the tail (-1: none)
        self.member = np.zeros((len(self.ids), left.m + right.m), dtype=bool)
        for piece, at, off in ((left, self._lmap, 0), (right, self._rmap, left.m)):
            has = at >= 0
            if piece.m:
                self.member[has, off:off + piece.m] = np.asarray(piece.member, dtype=bool)[at[has]]
        self._cube, self._rows, self._off, self.view = None, None, 0, False
        self._digests, self._hashed, self._units = None, {}, None

    def take(self, idx):
        """Joined's own pieces hold other rows: the names at `idx` as a matrix of their own cells."""
        idx = np.asarray(idx, dtype=np.int64)
        cells = np.stack([self.vals(f, 0, self.m, masked=False)[idx] for f in self.fields], axis=2)
        return Matrix(self.kind, self.floor, self.size, self.parts, self.a, self.b, [self.ids[int(i)] for i in idx], self.starts, self.ends, self.fields, cells, None, 0, self.member[idx], self.kept, False)

    def vals(self, field, j0, j1, masked=True):
        n, m1 = len(self.ids), self.left.m
        out = np.full((n, max(0, j1 - j0)), np.nan)
        if j0 < m1 and j1 > j0:
            L = self.left.vals(field, j0, min(j1, m1), masked)
            has = self._lmap >= 0
            out[has, :L.shape[1]] = L[self._lmap[has]]
        if j1 > m1 and j1 > j0:
            lo = max(j0, m1)
            R = self.right.vals(field, lo - m1, j1 - m1, masked)
            has = self._rmap >= 0
            out[has, lo - j0:] = R[self._rmap[has]]
        return out

    @property
    def nbytes(self):
        return 0                                                  # its pieces are the ones kept


def read_ids(M, k):
    """cells_id as an array: name x 2 (uint64), in M's order. A view of a cube whose digests stand: one read at slot k - the difference of two when M
    begins inside the cube, so what lies before M is no part of it; M holding some of the cube's slots (a part of the trading day) reads the stretch from
    its first to its last, the slots between included, and so can only ask again for a candle it never read, never miss one it did. A matrix
    read as one (Joined): its pieces' reads composed - a digest is a running sum over slots, so through a slot of the tail it is the settled
    piece's whole read plus the tail's through that slot, a name the tail lacks reading candles with nothing in them there; each piece's read
    is its own (a view's from the cube's digests, a built piece's hashed once with it), and a matrix read as one, made for each ask, hashes no
    cell again. Any other matrix, or a cube laid before its digests: M's own cells hashed by the same mix, once per slot for this M."""
    k = min(int(k), M.m)
    if k <= 0 or not M.n:
        return np.zeros((M.n, 2), dtype=np.uint64)
    if isinstance(M, Joined):
        m1 = M.left.m
        out = np.zeros((M.n, 2), dtype=np.uint64)
        for piece, at, kp in ((M.left, M._lmap, min(k, m1)), (M.right, M._rmap, k - m1)):   # each piece through its own slots of the k; a name the piece lacks reads candles with nothing in them there
            if kp <= 0:
                continue
            has = at >= 0
            if has.any():
                out[has] += read_ids(piece, kp)[at[has]]
            if not has.all():
                out[~has] += _digests(np.full((1, kp, len(M.fields)), np.nan), piece.starts[:kp], M.fields)[0, -1]
        return out
    if M._digests is not None:
        lo, hi = (int(M._cols[0]), int(M._cols[k - 1])) if M._cols is not None else (M._off, M._off + k - 1)
        rows = np.arange(M.n) if M._rows is None else M._rows
        end = np.asarray(M._digests[rows, hi], dtype=np.uint64)
        got = end - np.asarray(M._digests[rows, lo - 1], dtype=np.uint64) if lo > 0 else end
        f = None if M._units is None else M._units.of(rows)
        return got if f is None else got + units_id(f)                                 # the cells read in the units known at now: their identity says so
    hit = M._hashed.get(k)
    if hit is None:
        hit = np.zeros((M.n, 2), dtype=np.uint64)
        span = max(1, DIGEST_PIECE // (8 * len(M.fields) * max(1, M.n)))                     # the cells read a piece of slots at a time, never stacked whole beside the matrix: a digest through k is the sum of its pieces' own
        for j0 in range(0, k, span):
            j1 = min(k, j0 + span)
            block = np.stack([np.asarray(M.vals(f, j0, j1, masked=False), dtype=np.float64) for f in M.fields], axis=2)
            hit += _digests(block, M.starts[j0:j1], M.fields)[:, -1]
        M._hashed[k] = hit
    return hit


def cells_id(M, k):
    """THE ONE IDENTITY OF WHAT A DERIVATION READ (2026-11-04): {name: 16 bytes}, each of M's names' candles before M's slot k, every number of every
    field on its moment. A kept derivation holds exactly while this is the same, whatever else moved; it is keyed by this and the code that made it
    (never by the world's version), and by anything else it read that is no candle (a membership, a share count)."""
    raw = read_ids(M, k).tobytes()
    return {t: raw[i * 16:(i + 1) * 16] for i, t in enumerate(M.ids)}


def set_id(M, k=None):
    """THE IDENTITY OF A READ OVER SEVERAL NAMES (2026-11-04): its names, their candles before slot k (cells_id) and who was in the set at each of those slots, composed - what a table made from a set's
    read is kept by, never a stamp. k None: through M's last slot."""
    k = M.m if k is None else min(int(k), M.m)
    hit = M._hashed.get(("set", k))
    if hit is None:
        h = hashlib.blake2b(read_ids(M, k).tobytes(), digest_size=16)
        h.update(repr(list(M.ids)).encode("utf-8"))
        h.update(np.asarray(M.member[:, :k], dtype=bool).tobytes())
        hit = M._hashed[("set", k)] = h.hexdigest()
    return hit


class Identified(Matrix):
    """A PIECE OF A STRETCH AS ITS IDENTITY ALONE (identity): the names, slots and membership a matrix of it has, `read` its names' digests
    through its last slot (read_ids: name x 2, uint64) in the place of its cells."""

    def __init__(self, kind, floor, size, parts, a, b, ids, starts, ends, fields, member, kept, read):
        super().__init__(kind, floor, size, parts, a, b, ids, starts, ends, fields, None, None, 0, member, kept, False)
        self._hashed[self.m] = read

    def vals(self, field, j0, j1, masked=True):
        raise ValueError("an identity holds no cells: the %s of %d names at %s is world.matrix's to answer" % (field, self.n, self.size))

    def take(self, idx):
        idx = np.asarray(idx, dtype=np.int64)
        return Identified(self.kind, self.floor, self.size, self.parts, self.a, self.b, [self.ids[int(i)] for i in idx], self.starts, self.ends, self.fields, self.member[idx], self.kept, self._hashed[self.m][idx])

    @property
    def nbytes(self):
        return sum(int(x.nbytes) for x in (self.starts, self.ends, self.member, self.kept, self._hashed[self.m]))


_READ_AS = Memo(1 << 17)                                 # (a name, the slots it was read on, the inputs of its cells) -> (what they were answered from, their reading or None, their digest): _NameReads.ids. A few hundred bytes each; a stretch's end that moves on leaves its entry to be the oldest


class _NameReads:
    """THE READ OF A NAME'S CANDLES ON THE SLOTS OF A STRETCH, THE ONE A MATRIX IS BUILT BY AND AN IDENTITY IS MADE BY: from the universes'
    cube where it holds the name, else through the one accessor."""

    def __init__(self, ds, C, names, size, a, b, parts, starts, ends, flow):
        import candles
        self.ds, self.C, self.names, self.size, self.a, self.b, self.parts, self.starts, self.flow = ds, C, names, size, a, b, tuple(parts), starts, flow
        self.fields = FIELDS + (("mfv", "lit") if flow else ())
        self.in_cube = cube_slots(C, starts, ends, b)                    # A NAME THE CUBE HOLDS IS READ FROM THE CUBE, WHOEVER IS ASKED BESIDE IT (2026-11-04: a kept book's read at 4-hour candles took 161 s): the view is all or nothing, and a book's ask carries its benchmark, which no universe holds - one such name sent all 672 to the accessor, one by one
        self.past = set(past_held(ds, names, size, b)) if len(starts) else set()   # the names whose stretch reaches past what the world holds of them
        sp = XT.span(XT.Calendar.xnys(), b - 1, size)
        self.whole = sp is not None and int(sp[1]) == b                  # the stretch ends at a candle's end
        self.tb = {}
        self.one = candles.Pass()                                        # one look at the store for what is asked ahead and the reads it goes before
        if len(starts):                                                  # WHAT THE READS WILL ASK IS ASKED FIRST, AT ONCE (candles.live_ahead), told the read it goes before: of every name the cube does not answer, one the world holds past the end among
            with self.one.reads():
                candles.live_ahead([t for t in names if not self.held(t)], size, a, b, self.parts, flow)   # them (an end inside a candle is read as it stood there) - by who wants the identity too: an answer kept is no reason to leave the vendor unasked

    def ahead(self, names):
        """THE CANDLE UNDER WAY FROM THE MARKET'S ONE REPLY, of every name about to be read past what the world holds of it, at once (candles.tail): what the one accessor answers for it."""
        import candles
        names = [t for t in names if t in self.past]
        if names and not self.flow:
            self.tb = candles.tail(names, self.size, self.b, self.parts)

    def held(self, t):
        return self.in_cube is not None and t in self.C["laid"]

    def read(self, t, row):
        """`t`'s candles laid on the slots into `row` (slots x fields, NaN where it has none)."""
        import candles
        if self.held(t):
            C = self.C
            f = None if C.get("units") is None else C["units"].of([C["row"][t]])
            got = C["cube"][C["row"][t], self.in_cube]
            row[:] = got if f is None else as_known(got[None], FIELDS, f)[0]
            return
        got = self.tb.get(t)
        if got is not None and len(got["start"]) and int(got["start"][0]) == int(self.starts[0]):   # the stretch's first slot is the candle under way: the table's candle is the one accessor's whole answer
            lay(self.starts, got["start"], got, row, self.fields)
            return
        with self.one.reads():
            cols = candles.rows(t, self.size, self.a, self.b, self.parts, False, self.flow)   # A READ IS TO THE STRETCH'S END, AND THE END NAMES ITS REPLY (2026-11-06): b cut at a reply's reach reads that reply for every name however many land mid-pass (candle_store.reply) - read to a moment past it, a later name took a newer reply's tail for a candle straddling the end and fell to its own feed ask, an hour on the sector map
        on = (cols["start"] >= self.starts[0]) & (cols["start"] <= self.starts[-1])   # the accessor answers every candle overlapping [a, b); the matrix holds those begun in it
        if not on.all():
            cols = {k: v[on] for k, v in cols.items()}
        lay(self.starts, cols["start"], cols, row, self.fields)

    def _answered_from(self, t):
        """WHAT `t`'S CANDLES ARE ANSWERED FROM NOW, LOOKED AT: (the words, whether a reading says as much, session by session), or None while
        it is being written. Where the cube holds the name, the cube's own running digests over the slots, of the very cube read (a cube
        laid without them says nothing); past it what the store's files say (candles.version), and what holds the world's cells, which the
        accessor answers first. A reading is exact where the stretch ends at a candle's end and reaches no session the
        feed is still filling."""
        import candles
        C = self.C
        units = tuple(None if U is None else U.key() for U in (self.ds["matrix"].get("units"), (C or {}).get("units")))
        if self.held(t):
            D, lo, hi = C.get("digests"), int(self.in_cube[0]), int(self.in_cube[-1])
            if D is None:
                return None
            through = np.array(D[C["row"][t], hi], dtype=np.uint64)
            return ("the cube", (through - np.array(D[C["row"][t], lo - 1], dtype=np.uint64) if lo > 0 else through).tobytes()) + units, False
        words = (holder_version(self.ds, self.size),) + units
        got = candles.version(t, self.size, self.a, self.b, self.ds)
        return None if got is None else (words + got[0], self.whole and not got[1])

    def ids(self):
        """EACH NAME'S DIGEST THROUGH THE LAST SLOT (read_ids of the cells `read` lays), WITHOUT READING THEM WHERE READING AGAIN WOULD SAY THE
        SAME. A digest is kept with what its cells were answered from, looked at before and after they were read: the same words now, the
        same digest. The words moved and the reading did not (another session of the file, a file brought up with nothing new here): the same
        digest. Else that one name's cells are read, hashed and let go; what moved while they were read is answered and not kept."""
        import candles
        import derivations as _dv
        out = np.zeros((len(self.names), 2), dtype=np.uint64)
        if not len(self.starts):
            return out
        reading = lambda t: hashlib.blake2b(b"".join(np.asarray(x).tobytes() for x in candles.reading(t, self.size, self.a, self.b, self.ds)[1:]), digest_size=16).digest()
        slots_ = (self.size, self.parts, self.a, self.b, int(self.starts[0]), len(self.starts))
        unread = []
        for i, t in enumerate(self.names):
            _dv.tick(i, len(self.names))
            key = (t, slots_, _input_of(self.ds["by_t"][t]))
            now, kept = self._answered_from(t), _READ_AS.get(key)
            if kept is not None and now is not None:
                if kept[0] == now[0]:
                    out[i] = kept[2]
                    continue
                if now[1] and kept[1] is not None and reading(t) == kept[1] and self._answered_from(t) == now:
                    _READ_AS.put(key, (now[0], kept[1], kept[2]))
                    out[i] = kept[2]
                    continue
            unread.append((i, t, key, now))
        self.ahead([t for _i, t, _k, _n in unread if not self.held(t)])
        self.one.again()                                                 # a digest is kept under the words just looked at: its cells are read by no older look
        row = np.empty((len(self.starts), len(self.fields)))
        for i, t, key, was in unread:
            _dv.check()
            row[:] = np.nan
            self.read(t, row)
            out[i] = _digests(row[None], self.starts, self.fields)[0, -1]
            said = reading(t) if was is not None and was[1] else None
            if was is not None and self._answered_from(t) == was:
                _READ_AS.put(key, (was[0], said, out[i].copy()))
        return out


def settled_m(M):
    """How many of M's slots are its settled stretch: a matrix read as one (Joined) holds its candles under way after its first piece, whose identity moves with every reply."""
    while isinstance(M, Joined):
        M = M.left
    return M.m


def _units_of(ds, size):
    """The units at now of the cube that holds a size's candles (Units), or None where none holds them."""
    mx = ds.get("matrix")
    if mx is None or mx.get("cube") is None:
        return None
    if size == mx["size"]:
        return mx.get("units")
    return (cube(size) or {}).get("units")


def _own(ds, name):
    """THE NAME A CUBE'S ROW IS READ UNDER: a record's id, or a name no security carried (a group's line) as it is. A cube continued in
    place over a join still holds a row under the id the join absorbed, its old cells: that id is no record's, so its row is never read -
    the name is refused in words with the id its security stands under (dataset_query.NoSuchSecurity), its record's id given at the door
    (dataset_query.own_id)."""
    by_t = ds.get("by_t")
    if by_t is None or not isinstance(name, str) or name in by_t:
        return name
    import dataset_query as dq
    if dq.own_id(name, ds) is not None:
        raise dq.NoSuchSecurity(name, ds)
    return name


def _holder(ds, size):
    """THE CUBE THAT HOLDS THE CANDLES OF A SIZE in the world `ds`: the kept cube at its own size, the universes' cube at any other, or None: (cells, each name's row, the names laid, the slots' starts and ends, how far it reaches)."""
    mx = ds.get("matrix")
    if mx is None or mx.get("cube") is None:
        return None
    if size == mx["size"]:
        return mx["cube"], mx["row"], mx["row"], mx["starts"], mx["ends"], int(mx["ends"][-1])
    C = cube(size)
    return None if C is None else (C["cube"], C["row"], C["laid"], C["starts"], C["ends"], int(C["reach"]))


def held_read(ds, name, size):
    """WHAT THE WORLD HOLDS OF A NAME AT A SIZE, AS ONE IDENTITY (2026-11-14, a series built from it is kept by it): (the end of the last slot
    held_rows answers for it, the running digest of its cells through that slot - the cube's own, read_ids's mix) - one lookup. None where no
    cube holds the name at that size, or its digests are not laid (a reader then reads the cells themselves)."""
    got = _digest_through(ds, name, size, None)
    if got is None or got[0] is None:
        return None
    answered.world(name, size, got[0])                                        # THE WORLD ANSWERED through its held end (answered.py)
    return got


def held_id(ds, name, size, through):
    """THE IDENTITY OF A NAME'S CELLS AT A SIZE THROUGH THE MOMENT `through`, AS THE WORLD HOLDS THEM (a kept run is keyed by
    what the world answered it, as far as it read before where it is kept): the running digest through the last slot ended by then - one
    lookup; a cell after it is no part of it, a cell before it laid again with other content moves it. b"" where nothing is held by then;
    None where no cube holds the name at that size. An identity, never an answer: it writes nothing (answered.py)."""
    got = _digest_through(ds, name, size, int(through))
    return None if got is None else got[1]


def counted(in_group, read):
    """WHO A CALCULATION COUNTS AT EACH SLOT - the one owner every averaging asks: names x slots in the group by the group's own rule
    (`in_group`) AND with information there - `read`, what the asker read of the name at the slot (its candle's close, a level, a value
    made from its candles), NaN where nothing exists. WHAT HAS NO INFORMATION ENTERS NO CALCULATION: before a first candle, after a last
    and in a gap are one case, never counted as unchanged (unknown is not zero). The asker owns its candles; whether one exists is
    answered here alone."""
    return np.asarray(in_group, dtype=bool) & ~np.isnan(np.asarray(read, dtype=np.float64))


def _digest_through(ds, name, size, through):
    """(the end of the last slot held through `through` - the held end when None - and the running digest of the name's cells through it),
    (None, b"") when no slot is held by then, None where no cube holds the name at that size or its digests are not laid."""
    H = _holder(ds, size)
    if H is None:
        return None
    _cells, row, laid, _starts, ends, reach = H
    name = _own(ds, name)
    if name not in laid or name not in row:
        return None
    mx = ds["matrix"]
    dg = mx.get("digests") if size == mx["size"] else (cube(size) or {}).get("digests")
    if dg is None:
        return None
    j = int(np.searchsorted(ends, reach if through is None else min(through, reach), side="right")) - 1
    if j < 0:
        return None, b""
    d = np.asarray(dg[row[name], j], dtype=np.uint64)
    U = _units_of(ds, size)
    f = None if U is None else U.of([row[name]])
    return int(ends[j]), (d if f is None else d + units_id(f)[0]).tobytes()   # the cells as read in the units known at now


def holder_version(ds, size):
    """THE VERSION OF WHAT HOLDS A SIZE'S CANDLES in the world `ds` (2026-11-06), beside _holder: the world's own at the kept size, the universes'
    cube's record at any other - each written last, after the cells, at every laying (the matrix continued in place, keep_cube) - so a read of
    what the world holds at that size may be kept across reads by it. None where no cube holds the size: its candles are the store's."""
    mx = ds.get("matrix")
    if mx is None or mx.get("cube") is None:
        return None
    if size == mx["size"]:
        return ("the matrix", ds["mtime"])
    try:
        return ("the universes' cube", fileio.stat(cube_json(size)).st_mtime)
    except FileNotFoundError:
        return None


def laid_through(ds, size):
    """HOW FAR THE WORLD HOLDS THE CANDLES OF A SIZE (2026-11-04, THE NEWEST CANDLE HAS ONE VERSION): the end of what its cube has laid; a size no cube holds yet, the end of the world's last candle. A fact of this world: what it has read, never a claim that the vendor is done."""
    H = _holder(ds, size)
    return int(ds["matrix"]["ends"][-1]) if H is None else H[5]


def holds_to(ds, size):
    """HOW FAR THE WORLD HOLDS A NAME'S CANDLES OF A SIZE: name -> the moment - the cube's reach where a cube has laid the name, the end of the
    world's last candle where none has, candles.NEVER while there is no world."""
    import candles
    mx = ds.get("matrix")
    if mx is None:
        return lambda t: candles.NEVER
    H = _holder(ds, size)
    last = int(mx["ends"][-1])

    def to(t):
        t = _own(ds, t)
        return H[5] if H is not None and t in H[2] and t in H[1] else last
    return to


def past_held(ds, names, size, b):
    """THE NAMES WHOSE STRETCH TO THE MOMENT b (None open) REACHES PAST WHAT THE WORLD HOLDS OF THEM at a size (holds_to), in their order; every
    name while there is no world. The names a read may ask the feed for (_NameReads): a stretch inside what is held is the world's one version,
    whoever reads it; of one reaching past it, the feed is asked for the moments no answer has seen (candles._live)."""
    to = holds_to(ds, size)
    return [t for t in names if b is None or int(b) > to(t)]


def _held_slots(ds, name, size, t0, t1):
    """THE SLOTS IN WHICH THE WORLD ANSWERS A NAME'S STRETCH [t0, t1) (moments; None open) - those overlapping it that have ended by t1 and lie in what the
    cube has laid: (the cube's cells, the name's row in them, which slots, their starts, their ends), or None when it answers none. The one rule of what
    held_rows answers and held_end says; no cell is touched."""
    H = _holder(ds, size)
    if H is None:
        return None
    cells, row, laid, starts, ends, reach = H
    name = _own(ds, name)
    if name not in laid or name not in row:
        return None
    hi = reach if t1 is None else min(int(t1), reach)
    i = 0 if t0 is None else int(np.searchsorted(ends, int(t0), side="right"))
    j = int(np.searchsorted(ends, hi, side="right"))
    return None if j <= i else (cells, row[name], slice(i, j), starts[i:j], ends[i:j])


def held_end(ds, name, size, t0, t1):
    """HOW FAR THE WORLD ANSWERS A NAME'S STRETCH [t0, t1): the end of the last slot held_rows would answer, or None where it would answer none - for who
    must know where the world's part ends and reads none of it. A look, never an answer: no cell is read and nothing is written (answered.py)."""
    on = _held_slots(ds, name, size, t0, t1)
    return None if on is None else int(on[4][-1])


def held_rows(ds, name, size, t0, t1, parts):
    """A NAME'S CANDLES AS THE WORLD HOLDS THEM (2026-11-04, THE NEWEST CANDLE HAS ONE VERSION: a candle is what the vendor said as last asked, it has versions and never becomes final, and the chart read the store while the map read the cube): the candles
    overlapping [t0, t1) (moments; None open) that have ended by t1 and lie in what the cube has laid, in the one accessor's columns - (columns, the end of the last slot they cover) - or None when the world holds none of them. A candle not ended by t1 is
    never answered here: the moment asked reads it as it stood."""
    import candles
    on = _held_slots(ds, name, size, t0, t1)
    if on is None:
        return None
    cells, at, slots, starts, ends = on
    st, en = np.asarray(starts, dtype=np.int64), np.asarray(ends, dtype=np.int64)
    held = np.array(cells[at, slots, :], dtype=np.float64)
    U = _units_of(ds, size)
    f = None if U is None else U.of([at])
    if f is not None:
        held = as_known(held[None], FIELDS, f)[0]                              # THE UNITS KNOWN AT NOW: a split after it divided back out
    on = candles._keys(XT.Calendar.xnys(), st, en, size, parts, False)[2] & ~np.isnan(held[:, FIELDS.index("c")])     # the parts of the trading day asked, a slot with a candle in it
    out = {"start": st[on], "end": en[on], "seen": np.full(int(on.sum()), candles.WHOLE, dtype=np.int64), "ok": np.ones(int(on.sum()), dtype=bool)}   # the accessor's columns: what the world holds, it holds whole
    for k, f in enumerate(FIELDS):
        out[f] = held[on, k]
    answered.world(name, size, int(en[-1]))                                   # THE WORLD ANSWERED these candles (answered.py: written by the answerer)
    return out, int(en[-1])


def final_cut(ds, first, size, parts, end):
    """THE FIRST CANDLE THE WORLD DOES NOT HOLD at a size, within [first, end]: the start of the slot holding the moment it has laid through, or that moment between slots
    (world.matrix's own split). What a table's identity is read through, so that asking for it builds no candle under way."""
    final = laid_through(ds, size)
    return max(first, min(XT.slot_floor(XT.Calendar.xnys(), final, size, parts), end))


def vendor_newest(size, stretches, t0, t1):
    """THE VENDOR'S NEWEST CANDLE of a security of `size` begun in [t0, t1) (nanoseconds), read under each ticker the security carried there
    (stretches: [label, start, end]) through the store's one raw read (candle_store.read: the rows as traded, no split applied, nothing
    asked) -> (its start, its end, its close - None when it has none -, the ticker it was read under), or None when the store holds no
    candle of it there."""
    import candle_store as cs
    best = None
    for lab, s_, e_ in stretches:
        a, b = max(int(t0), int(s_)), min(int(t1), int(e_))
        if a >= b:
            continue
        got = cs.read(size, lab.replace("-", "."), a, b)
        if len(got["start"]) and (best is None or int(got["start"][-1]) > best[0]):
            c = float(got["c"][-1])
            best = (int(got["start"][-1]), int(got["end"][-1]), None if np.isnan(c) else c, lab)
    return best


def newest_differs(ds, vendor=vendor_newest):
    """THE NEWEST CANDLE IS THE VENDOR'S - the guard at the seam between the raw store and the prepared candles. A split is judged by the
    prices across its day (identity.moves_across) and re-bases the candles before that day, never the one it begins on or any after. So of
    the sessions a world's facts were built from, the newest candle a living security has carries no split, and an adjustment found on it
    is one applied where none can apply (a split dated after it, or any other path that moved a number). THAT CANDLE IS THE VENDOR'S
    NEWEST IN THOSE SESSIONS, NOT THE WORLD'S NEWEST: the facts read every session the store holds, the world holds a candle once it has
    ended, and a split executed at the open of a session whose candle has not ended re-bases the world's newest candle, rightly (found on
    JOB, OFAL and NCI: each a reverse split at the open of a session the store held while its candle was still forming, their newest
    candles in the world x30, x10 and x8 as they should be, and the vendor's candle of that session already in the new units).
    For every living security the world lays: the vendor's newest candle from the world's newest candle of it to the end of the sessions
    its facts were built from (its record's stretches) - vendor(size, stretches, t0, t1) - against that same candle as the one accessor
    serves it (candles.rows over it: what the chart, the map and the engine read; the world's where the world holds it, the store's after;
    over every part of the trading day, as the vendor's is). Both read one stored row: a session the facts were built from is settled in
    the store, never the feed's reply of a session under way. -> [{"t", "ticker", "start" (ms), "served", "vendor", "factor" (served /
    vendor)}] for each that differs, the furthest first; a security the vendor's store holds no candle of there is a difference with
    vendor None."""
    import candles
    mx = ds["matrix"]
    size = mx["size"]
    out = []
    for m in ds["recs"]:
        if m["life"][1] is not None or m.get("row") is None or m["last"] < m["first"]:
            continue
        a = int(mx["starts"][m["last"]])
        judged = max(int(e_) for _l, _s, e_ in m["stretches"])          # the end of the sessions its facts were built from
        got = vendor(size, m["stretches"], a, judged)
        if got is None:
            out.append({"t": m["t"], "ticker": next((l_ for l_, s_, e_ in m["stretches"] if s_ <= a < e_), None), "start": a // 1_000_000,
                        "served": None, "vendor": None, "factor": None})
            continue
        s, e, v, lab = got
        srv = candles.rows(m["t"], size, s, e, candles.EVERY_PART)
        k = np.flatnonzero(srv["start"] == s)
        served = float(srv["c"][k[-1]]) if len(k) and not np.isnan(srv["c"][k[-1]]) else None
        if v is None or served is None or served != v:
            out.append({"t": m["t"], "ticker": lab, "start": s // 1_000_000, "served": served, "vendor": v,
                        "factor": (served / v) if (v and served is not None) else None})
    out.sort(key=lambda d: (d["factor"] is not None, -abs(np.log(d["factor"])) if d["factor"] else 0.0, d["t"]))
    return out


def hand(ids, starts, ends, cols, member, size="1D"):
    """A WORLD OF HAND-MADE CANDLES (2026-11-01, the gate red on bbe7ca4: six rigs each wrote their own copy of the matrix - one lacked the
    names' index the table reads, most answered every stretch with their whole history - and passed or failed by the clock): the maker
    world.matrix is, (ds, kind, floor, size, a, b, parts) -> a Matrix of the slots begun in [a, b), over arrays a rig writes (cols: field
    -> name x slot; member: name x slot). The one class for the server and the rigs: a rig's world cannot lack what the server's has, nor
    answer a stretch it was not asked."""
    every, fields = list(ids), list(cols)
    at = {t: i for i, t in enumerate(every)}
    starts, ends = np.asarray(starts, dtype=np.int64), np.asarray(ends, dtype=np.int64)
    cube = np.stack([np.asarray(cols[f], dtype=np.float64) for f in fields], axis=2)
    member = np.asarray(member, dtype=bool)

    def make(ds, kind, floor, size_, a, b, parts, ids=None, flow=False):
        if size_ != size:
            raise ValueError("a hand world of %s candles asked for %s candles" % (size, size_))
        j0, j1 = int(np.searchsorted(starts, int(a), side="left")), int(np.searchsorted(starts, int(b), side="left"))
        rows = None if ids is None else np.array([at[t] for t in ids if t in at], dtype=np.int64)   # A NAMED LIST, as world.matrix answers it: those names the world holds, in the order asked
        names = every if rows is None else [every[int(r)] for r in rows]
        return Matrix(kind, floor, size, parts, int(a), int(b), names, starts[j0:j1], ends[j0:j1], fields, cube, rows, j0, (member if rows is None else member[rows])[:, j0:j1],
                      np.zeros(j1 - j0, dtype=np.int64), True)
    return make


def members_of(ds, kind, floor):
    """THE SET'S MEMBERSHIP OVER THE KEPT TRADING DAYS, one fact computed once per (set, floor) in a world: records x kept days, True
    where the record is in the set on the day (dq.umask over the record's own window, False outside it) - what every matrix, fit and
    member ask slices (before, each walked all 24,772 records through umask again: 0.6-1.3 s an ask). Kept in the world's own cache: a
    rebuilt dataset or a world as of another close starts empty."""
    import dataset_query as dq
    key = (kind, float(floor), b"" if ds["matrix"].get("units") is None else ds["matrix"]["units"].key())   # the cells read in the units known at now
    cache = dq._cache(ds, "membership")
    hit = cache.get(key)
    if hit is None and "_full" not in ds:
        hit = cache[key] = _members_kept(ds, kind, floor)
    if hit is None and "_full" in ds:                                        # THE WORLD AS OF A MOMENT IS A VIEW (2026-10-29): its membership is the one world's over the slots closed by the moment, the records listed by then - a day's membership is that day's fact
        import tables as _tb
        hit = cache[key] = _tb.Rows(members_of(ds["_full"], kind, floor), ds["_born"], ds["_H"] + 1, dtype=bool)   # A VIEW, NO COPY (2026-11-04): six worlds x three sets kept 954 MB of a busy process's 1.4 GB
    return hit


def _members_made(ds, kind, floor):
    """The set's membership worked out: every record through the one membership rule (dq.umask)."""
    import dataset_query as dq
    import derivations as _dv
    mx = ds["matrix"]
    hit = np.zeros((len(ds["recs"]), len(mx["starts"])), dtype=bool)
    for i, m in enumerate(ds["recs"]):
        if i % 2000 == 0:
            _dv.check()                                                          # a cancelled ask stops inside the membership's first build too
        if m.get("row") is not None and m["last"] >= m["first"]:
            hit[i, m["first"]:m["last"] + 1] = dq.umask(ds, m, kind, floor)
    return hit


MEMBERS_READ = ("t", "holder", "label", "labels", "kind", "type", "sp", "first", "last", "row")   # what the membership rule reads of a record


def members_code():
    """The code a membership is made by: the rule's functions, never the rest of the dataset's module (a function added to it made them all again, 27 s at a first menu ask, 2026-11-05).
    A release says it at its start (serve.py's /landing?do=page), so the disk line names the files no release that runs reads (held_files, releases.codes)."""
    import kept
    return kept.code_id(_members_made, follow=True, also=("world", "dataset_query"))


def _members_kept(ds, kind, floor):
    """A SET'S MEMBERSHIP, ONE FILE ON THE MACHINE (2026-11-04: 53 MB in every process per set, the world set 4.9 s and 666 MB of the cube's pages in each): uint8, records x kept days, mapped,
    in KEPT/members as kind~<its code>~<the hash of what it read> - the cube's cells (its file, and what each row's digests hold at the last slot: a row laid again in place leaves the file's name as it was; a cube with no
    digests is never written in place), what the rule reads of each record, the rule's code. A rebuild that moved none of them reads the same file; one
    that did writes a new file beside it; a membership no key reaches any more is never read again, and the machine's keeper takes it when the disk needs room (keeper.py). A hand world (no cube file) works it out and keeps it in its own cache."""
    import dataset_query as dq
    import kept
    mx = ds["matrix"]
    file_ = mx.get("file")
    if file_ is None:
        return _members_made(ds, kind, floor)
    cached = dq._cache(ds, "membership_read")
    read = cached.get("hash")
    if read is None:
        h_read = hashlib.blake2b(json.dumps([[m.get(k_) for k_ in MEMBERS_READ] for m in ds["recs"]], separators=(",", ":"), sort_keys=False).encode("utf-8"), digest_size=16)
        if mx.get("digests") is not None:
            h_read.update(np.asarray(mx["digests"][[m["row"] for m in ds["recs"] if m.get("row") is not None], len(mx["starts"]) - 1]).tobytes())
        read = cached["hash"] = h_read.hexdigest()
    units_key = b"" if mx.get("units") is None else mx["units"].key()
    if units_key:
        read = hashlib.blake2b(read.encode("utf-8") + units_key, digest_size=16).hexdigest()   # the cells as read in the units known at now: derived at each ask, the clock moves
    code = members_code()
    h = hashlib.blake2b((file_ + "|" + read + "|" + repr((kind, float(floor))) + "|" + code).encode("utf-8"), digest_size=8).hexdigest()
    folder = paths.kept_dir("members")
    p = folder / ("%s~%s~%s.bin" % (str(kind), code[:CODE_IN_NAME], h))
    shape = (len(ds["recs"]), len(mx["starts"]))
    if not p.exists():
        made = _members_made(ds, kind, floor)
        folder.mkdir(parents=True, exist_ok=True)
        tmp = fileio.tmp_of(p)
        made.tofile(tmp)
        fileio.lay_once(tmp, p)                                                  # the name says what it read: another maker's file there is this one
    return np.memmap(p, dtype=bool, mode="r", shape=shape)


CODE_IN_NAME = 16                                                                # the characters of its code a membership's file name holds


def _members_unread(folder, kind, living):
    """THE MEMBERSHIP FILES NO LIVING CODE READS (2026-11-10: 'the newest two stand' took a file from a third release that still read
    it - a release now lives while a page it served is open): of `kind`, each whose code is none of `living` (every listed release's, and the maker's own), and each
    but the newest of a living code's (a world that code no longer reads). A name of the old form holds no code. -> [path]."""
    mine = {c[:CODE_IN_NAME] for c in living}
    out, by_code = [], {}
    for f in folder.glob("%s~*.bin" % kind):
        parts = f.name[:-len(".bin")].split("~")
        if len(parts) != 3 or parts[1] not in mine:
            out.append(f)
            continue
        try:
            by_code.setdefault(parts[1], []).append((f.stat().st_mtime, f))
        except FileNotFoundError:
            pass
    for files in by_code.values():
        out += [f for _m, f in sorted(files)[:-1]]
    return out


_NAMED = Memo(cap=64)                                                            # (a matrix json, its time) -> the stem of the cube it names


def held_files():
    """WHAT THE DISK HOLDS THAT NO VERSION READS (2026-11-10: a release left alive while a page it served is open keeps the maps it made, and
    Windows refuses to remove a mapped file however it is swept): the cube files beside each matrix json that it no longer names, and the membership files no listed
    release's code reads - each held by a process's map, or the next sweep's to take (a cube), or the machine's keeper's when the disk needs room (a membership). Measured that day: a process lets go of a map only when an ask makes it read the
    world again, or when it exits; an idle one keeps what it mapped. -> [(path, bytes)]."""
    out = []
    for j in location().glob("*/*.json"):
        try:
            key = (str(j), j.stat().st_mtime_ns)
            keep = _NAMED.get(key)
            if keep is None:
                named = fileio.read_json(j).get("file")
                keep = _NAMED.put(key, Path(named).stem if named else "")   # a json is read again only when it moves (the disk line asks every 15 s)
        except (OSError, ValueError):
            continue
        out += [p for p in j.parent.glob(j.stem + "~*") if p.suffix in (".bin", ".cells", ".read") and p.stem != keep]
    folder = paths.kept_dir("members")
    if folder.exists():
        living = releases.codes("members")
        for kind in sorted({f.name.split("~")[0] for f in folder.glob("*~*.bin")}):
            out += _members_unread(folder, kind, living)
    sized = []
    for p in out:
        try:
            sized.append((p, p.stat().st_size))
        except FileNotFoundError:
            pass
    return sized


def _members_unread_selftest(chk):
    """THE MEMBERSHIPS NO RELEASE READS (the disk line's, held_files) LEAVE OUT EVERY LIVING CODE'S FILE: three releases' codes and a dead one, each with files of two worlds."""
    import scratch
    td = Path(scratch.folder(prefix="orchard-members-unread-"))
    try:
        names = {}
        for i, (code, h) in enumerate([("k1", "w1"), ("k1", "w2"), ("k2", "w2"), ("k3", "w1"), ("k3", "w2"), ("dead", "w2")]):
            p = td / ("sp500~%s~%s.bin" % ((code * 20)[:CODE_IN_NAME], h))
            p.write_bytes(b"x")
            os.utime(p, (1_700_000_000 + i, 1_700_000_000 + i))
            names[(code, h)] = p.name
        (td / "sp500~0123456789abcdef.bin").write_bytes(b"x")                        # the old form, no code in its name
        (td / ("sp500macro~%s~w2.bin" % ("k1" * 20)[:CODE_IN_NAME])).write_bytes(b"x")  # another kind is no file of this one
        living = {"k1" * 20, "k2" * 20, "k3" * 20}
        gone = sorted(f.name for f in _members_unread(td, "sp500", living))
        want = sorted([names[("k1", "w1")], names[("k3", "w1")], names[("dead", "w2")], "sp500~0123456789abcdef.bin"])
        chk("THE MEMBERSHIPS NO RELEASE READS LEAVE OUT WHAT EVERY LIVING CODE READS (2026-11-10, item 11): three releases' codes each keep their newest, a third release's file the old 'newest two' "
            "took stands; a dead code's, an older world's and an old-form name go; another kind is not this kind's", gone == want, (gone, want))
        old_rule = sorted(f.name for f in sorted(td.glob("sp500~*.bin"), key=lambda f: f.stat().st_mtime)[:-2])
        chk("...and the old rule did take it (the rig's own check: newest two by time)", names[("k2", "w2")] in old_rule, old_rule)
        g, kept_was, codes_was = globals(), paths.KEPT, releases.codes
        world_was = g["WORLD"]
        try:                                                                   # THE DISK LINE'S FILES: a world folder and a kept root by hand, the set's codes by hand
            g["WORLD"], paths.KEPT = td / "world", td / "kept"
            (td / "world" / "1-day").mkdir(parents=True)
            (td / "kept" / "members").mkdir(parents=True)
            fileio.write_json(td / "world" / "1-day" / "@universes.json", {"file": "@universes~new.bin"})
            for n_ in ("@universes~new.bin", "@universes~new.cells", "@universes~old.bin", "@universes~old.cells", "@universes.lock"):
                (td / "world" / "1-day" / n_).write_bytes(b"x" * 10)
            for n_ in ("sp500~%s~w1.bin" % ("k1" * 20)[:CODE_IN_NAME], "sp500~%s~w2.bin" % ("k1" * 20)[:CODE_IN_NAME], "sp500~%s~w2.bin" % ("gone" * 10)[:CODE_IN_NAME]):
                (td / "kept" / "members" / n_).write_bytes(b"y" * 7)
            os.utime(td / "kept" / "members" / ("sp500~%s~w1.bin" % ("k1" * 20)[:CODE_IN_NAME]), (1_700_000_000, 1_700_000_000))
            releases.codes = lambda name, at=None: {"k1" * 20} if name == "members" else set()
            held = sorted((p_.name, n_) for p_, n_ in held_files())
        finally:
            g["WORLD"], paths.KEPT, releases.codes = world_was, kept_was, codes_was
        want = sorted([("@universes~old.bin", 10), ("@universes~old.cells", 10), ("sp500~%s~w1.bin" % ("k1" * 20)[:CODE_IN_NAME], 7), ("sp500~%s~w2.bin" % ("gone" * 10)[:CODE_IN_NAME], 7)])
        chk("WHAT THE DISK HOLDS THAT NO RELEASE READS (2026-11-10, item 11's third: the supervisor's disk line): a cube its json no longer names, an older world's membership of a "
            "listed code and a membership of a code no release runs, each with its bytes; the cube named, the newest of a listed code and the lock are not", held == want, (held, want))
    finally:
        import shutil as _sh
        _sh.rmtree(td, ignore_errors=True)


def keep_members(log=print):
    """EVERY UNIVERSE'S MEMBERSHIP MADE BEFORE A READER ASKS (2026-11-05: at 01:38 a first menu ask stood 27 s making them): the refresh's, each time a world stands. Kept already, this only hashes what it read."""
    import dataset_query as dq
    ds = dq._load()
    if ds["matrix"] is None:
        return
    t0 = time.time()
    for kind in dq.UNIVERSES:
        members_of(ds, kind, dq.FLOOR)
    log(f"the universes' memberships stand, {time.time() - t0:.0f}s")


# ---------------------------------------------------------------- THE UNIVERSES' CUBE AT A SIZE (the market-wide table at every size, 2026-11-03)
UNIVERSES_SET = "@universes"                             # the cube of every security a universe ever held (dataset_query.UNIVERSES), at a size the page asked
ROOM = 8                                                 # a cube is laid with room for an eighth more names than the universes hold: a name that joins later takes a free row
JSON_EVERY = 60.0                                        # seconds between the json writes along a lay (the names laid so far serve); a rig sets it to 0
_CUBES = {}                                              # size -> (its json's mtime, the cube loaded): A VALUE KEPT IN MEMORY, the request threads share it
_CUBES_LOCK = threading.Lock()
WANTS = {}                                          # the sizes this process has marked wanted (the marker touched once)


def size_folder(size):
    """A SIZE'S FOLDER, ITS NAME TELLING EVERY SIZE APART ON ANY FILESYSTEM (2026-11-05: on a disk that knows no case two sizes' folders were one, so a cube of one could not be laid): <count>-<unit word>."""
    return location() / ("%d-%s" % XT.named(size))


def cube_json(size):
    """The universes' cube's json at `size`: its names, which of them are laid whole, its slots, its reach, the cube file it names."""
    return size_folder(size) / (UNIVERSES_SET + ".json")


def universe_names(ds):
    """THE NAMES THE UNIVERSES EVER HELD: every record in one of the treemap's universes (dataset_query.UNIVERSES) on any kept trading day,
    in the kept matrix's row order - the rows of the universes' cube at every size."""
    import dataset_query as dq
    on = np.zeros(len(ds["recs"]), dtype=bool)
    for kind in dq.UNIVERSES:
        on |= members_of(ds, kind, dq.FLOOR).any(axis=1)
    return [m["t"] for m, k in zip(ds["recs"], on) if k]


def cube(size):
    """THE UNIVERSES' CUBE AT `size` AS IT STANDS ON DISK, or None: {names (its rows, in order), row, laid (name -> the hash of the inputs its
    row was laid from: the rows whose cells are whole), starts / ends (its slots: the one cut over every part of the trading day, from the
    facts' start through the calendar's end when it was laid), reach (the moment through which its cells are laid, AS OF THIS PROCESS'S NOW),
    cube (memory-mapped, read only - a row not in `laid` and a cell past `reach` are never read), read_from (the calendar index of the first
    trading day of each row's reading, kept beside the cells for the keeper alone: _Reading), laid_from, file, built}. Loaded
    again when its json changed (keep_cube writes the cells in place and the json last).
    A CUBE IS READ AS OF NOW: the machine's refresh lays a cube on as each slot ends, past a frozen instance's moment, and what it laid after
    that moment is the future there. So the reach read here is never past now, and every reader of the cube - held_rows, laid_through,
    cube_slots, a matrix split at the reach - reads it through now, as a store read holds no row begun at or after now. A slot is laid only
    once it has ended, so on the machine's own clock the reach is never past now and this is the reach itself."""
    j = cube_json(size)
    try:
        mt = fileio.stat(j).st_mtime
    except FileNotFoundError:
        with _CUBES_LOCK:
            _CUBES.pop(str(size), None)                       # a cube dropped: this process lets go of its map, or its files could never be swept
        return None
    with _CUBES_LOCK:
        hit = _CUBES.get(str(size))
    if hit is not None and hit[0] == mt:
        return hit[1]
    d = fileio.read_json(j)
    if d["size"] != size:                                                       # the disk's folders know no case: the folder of one size can be another's, and only the cube says which it is
        return None
    mm = np.memmap(j.parent / d["file"], dtype=np.float64, mode="r", shape=tuple(d["shape"]))
    c = {"size": d["size"], "names": d["names"], "row": {t: i for i, t in enumerate(d["names"])}, "laid": d["laid"],
         "starts": np.array(d["starts"], dtype=np.int64), "ends": np.array(d["ends"], dtype=np.int64), "reach": XT.by_now(int(d["reach"])),
         "brought": d.get("brought"), "cube": mm, "digests": _digest_map(j.parent / d["file"], d["shape"]), "read_from": d.get("read_from"), "laid_from": d["laid_from"], "file": d["file"], "built": d["built"], "facts_built": d["facts_built"]}
    _pending(d["facts_built"])                                          # its facts' splits read now, at its load, while the json names them (never later, by a Units)
    c["units"] = Units(d["names"], d["facts_built"])                    # THE UNITS OF ITS CELLS AT NOW (Units)
    with _CUBES_LOCK:
        _CUBES[str(size)] = (mt, c)
    return c


def cube_slots(C, starts, ends, b):
    """Each asked slot's index in the universes' cube, or None: the stretch inside its reach, every slot asked one of its slots (an ask's
    parts are cut as the cube's every part is: its slots are among the cube's) AND ENDED BY b (2026-11-04: the cube holds a candle whole,
    and a stretch ending inside it was handed its later close, a read of the future: that candle is read as it stood there)."""
    if C is None or int(b) > C["reach"] or not len(starts) or int(ends[-1]) > int(b):
        return None
    cs_ = C["starts"]
    if not len(cs_):
        return None
    j = np.searchsorted(cs_, starts)
    if j[-1] >= len(cs_) or not np.array_equal(cs_[j], starts):
        return None
    return j


def cube_serves(C, names, starts, ends, b):
    """The rows and slot indexes of the universes' cube that answer an ask, or None: its slots (cube_slots), and every name asked laid whole in it."""
    j = cube_slots(C, starts, ends, b)
    if j is None:
        return None
    rows = []
    for t in names:
        r = C["row"].get(t)
        if r is None or t not in C["laid"]:
            return None
        rows.append(r)
    return np.array(rows, dtype=np.int64), j


def want(size):
    """A CUBE ASKED FOR (2026-11-04: three measure scripts reading live's data had marked two cubes nobody read, 47 GB in progress and some 140 GB queued, by a file any process could write): a universe's read at a size with no cube, noted in this process's memory with who asked. The serving program answers /wants from it, the refresh asks that of the live server alone (its own queue), so a suite or a script wants nothing, whatever it reads: no mark exists to write. Lost at a restart and born again at the next ask; a lay once begun continues from its json, which is the fact that it was wanted."""
    if asking.allowed() and str(size) not in WANTS:            # a read that may not ask for more wants no cube laid: it reads name by name, as this one does
        import derivations as D
        WANTS[str(size)] = {"at": time.strftime("%Y-%m-%d %H:%M:%S"), "pid": os.getpid(), "job": D.current(), "argv": " ".join(sys.argv[:3])}


def _inputs_of(facts, names=None):
    """Each security's own inputs to its cells (cube_inputs' per-security form: whether it holds its ticker, its tickers over time, its
    splits, the end of its life), hashed: name -> hash, of the securities in `names` (None: every one). A row whose hash moved is laid again whole.
    THE END OF AN OPEN LABEL IS NO INPUT (the measure of 2026-12-15: every living row of the 1D matrix and of the universes' cubes was laid
    again whole each time the store took a session, 12,451-13,170 rows in 86-172 s, because a living holder's last stretch ends at its
    ticker's newest priced session and that end was hashed here): the read of its candles takes that label as open to the right
    (candles.open_to_the_right, the one rule), so no cell depends on where it ends. Every other end bounds what is read, and stays."""
    return {f["t"]: _input_of(f) for f in facts["securities"] if names is None or f["t"] in names}


def _input_of(f):
    """One security's own inputs to its cells (_inputs_of), from its facts or its record in a world."""
    import candles
    return hashlib.blake2b(json.dumps([bool(f["holder"]), _bounding(f, candles.open_to_the_right(f)), f["split_moments"], f["life"][1]], separators=(",", ":")).encode(), digest_size=8).hexdigest()


def _bounding(f, open_):
    """A security's tickers over time as they bound the read of its candles: every stretch whole, but an open last label as its ticker and where it begins."""
    st = [list(s) for s in f["stretches"]]
    return st[:-1] + [s[:2] for s in st[-1:]] if open_ else st


MACHINE_ROOM = 100 * 10 ** 9                             # bytes a lay leaves free on the disk: the machine's room to keep writing its store, its logs and the archive. A lay that would leave less is not started. Said here and nowhere else.


class NoRoom(Exception):
    """A lay that would not leave the machine room."""


def _cube_bytes(rows, slots):
    """What a new cube's two files take on the disk at once: its rows' room is allocated when the files are made, every field of every slot, and each slot's digests (two 8-byte lanes)."""
    return int(rows) * int(slots) * (8 * len(FIELDS) + 16)


def room_for(rows, slots, folder):
    """A lay of that shape against the disk's own numbers: {needs, free, reserve, fits}."""
    needs, free = _cube_bytes(rows, slots), shutil.disk_usage(folder).free
    return {"needs": needs, "free": free, "reserve": MACHINE_ROOM, "fits": needs + MACHINE_ROOM <= free}


_LAYS = Memo(cap=64)                                                             # (a matrix json, its time) -> (when its lay was built, the file it names)


def last_lay():
    """THE BYTES THE LAST LAYING WROTE - the machine's next large write, as measured (the keeper's need, keeper.py): of every matrix json under the world (a lay under
    way's too), the one whose lay was built last; its cube, the digests and the reading beside it, as the disk holds them (a lay of an
    earlier format wrote no reading). A lay allocates its whole room when its files are made,
    so these are the bytes it wrote. -> {"file", "built", "bytes"}, or None while the world holds no cube."""
    best = None
    for j in location().glob("*/*.json"):
        try:
            key = (str(j), j.stat().st_mtime_ns)
            hit = _LAYS.get(key)
            if hit is None:
                d = fileio.read_json(j)
                hit = _LAYS.put(key, (d.get("built") or "", d.get("file") or ""))   # a json is read again only when it moves (the supervisor asks every 15 s)
        except (OSError, ValueError):
            continue
        built, file_ = hit
        if not file_:
            continue
        cube_p = j.parent / file_
        try:
            n = cube_p.stat().st_size + _digest_file(cube_p).stat().st_size
        except FileNotFoundError:
            continue
        rf = _reading_file(cube_p)
        if rf.exists():
            n += rf.stat().st_size
        if best is None or built > best["built"]:
            best = {"file": "%s/%s" % (j.parent.name, file_), "built": built, "bytes": n}
    return best


def _why_anew(C, size, names, final, code, cal):
    """Why a cube is laid anew, None when it is continued where it stands."""
    if C is None:
        return "no cube yet"
    if C["laid_from"]["code"] != code:
        return "the builder changed"
    if final > int(C["ends"][-1]):
        return "the store's reach passed its last slot"
    if len([t for t in names if t not in C["row"]]) > C["cube"].shape[0] - len(C["names"]):
        return "its rows are full"
    k0 = int(np.searchsorted(C["starts"], C["reach"], side="left"))
    sl = XT.slots(cal, C["reach"], final, size, EVERY_PART)
    if [s for s, _e in sl] != C["starts"][k0:k0 + len(sl)].tolist() or [e for _s, e in sl] != C["ends"][k0:k0 + len(sl)].tolist():
        return "the calendar's slots moved"
    return None


def keep_cube(size, log=print, said=None):
    """The universes' cube at `size` kept current (_keep_cube), the facts it lays from held open until its json names them (_hold_facts).
    said(done, total, unit): its count as it goes - the names it has passed of the names it lays or continues (its caller's: the refresh's work under way)."""
    import contextlib
    with contextlib.ExitStack() as hold:
        R = hold.enter_context(restating(cube_json(size)))      # ended last, once the json names the facts it laid from
        return _keep_cube(size, log, hold, said or _unsaid_count, R)


def _unsaid_count(done, total, unit):
    """A count nobody reads."""


class _Unsaid:
    """A PIECE OF WORK NOBODY READS (a caller that keeps no list of its work under way): its step and its count go nowhere."""

    def at(self, step):
        pass

    def said(self, done, total, unit):
        pass


@contextlib.contextmanager
def _unsaid(work, step=None):
    yield _Unsaid()


def _keep_cube(size, log, hold, said, R):
    """THE UNIVERSES' CUBE AT A SIZE, KEPT CURRENT (the market-wide table at every candle size - a lifelong cluster's line at
    a size other than the kept matrix's read its members file by file, minutes a stack). Laid once over the slots of the one cut from the
    facts' start through the calendar's end (every part of the trading day; an ask's parts are among them), one row per name the universes
    ever held (universe_names) with room for names that join; then CONTINUED IN PLACE at every call, the json last: the slots settled since
    its reach laid for every laid row, through the last candle every name's records have seen through (candles.reached_through); a name whose inputs changed (a split, a
    ticker's stretch) laid again whole, one whose reading differs from what the store answers now read again from the first slot that
    differs (_to_read_again: each row keeps beside its cells one identity per trading day of what it read, _Reading); a name the universes
    took in laid in a free row. Laid anew - a new file, the old swept once no process maps it - when this builder's code changed, the
    calendar's slots over the new stretch differ from the cube's (a changed holiday), the store's reach passed its last slot or its rows are
    full. The lay reads through the accessor as any reader does - the archive asked for what it lacks (the data worker's own pass is where
    fetching belongs) - and a name whose settled sessions the archive still lacks after asking is not laid (candles.lacking) and read again
    next time; a reader reads it through the accessor until it is. A new lay takes the names the cube on disk held first and the ones it
    lacked last, so the json written along the way serves the old cube's names within its first minute. A row is written whole before its name is listed as laid, so a reader
    never reads a half-laid row; a row laid again over a correction is rewritten under its readers (the correction's new cells beside the
    old for a moment). The json is written every minute along the way: the names laid so far serve, and in a continuation the reach stays
    the old one until every laid row is continued; A PASS THAT MOVES NOTHING WRITES NOTHING: a json that would say what the one there says is not
    written again, so no reader takes the cube for another one; A NEW LAY OVER A CUBE ON DISK SERVES THAT CUBE UNTIL THE NEW ONE HOLDS EVERY NAME IT HAD
    LAID (2026-11-03: the first minute's json of a relay named 65 names, and the stack's lines were built per ask for the forty minutes the
    other 2,000 took - a name's file is first brought up to the new session, a second apiece). Returns {laid, again, continued, lacking,
    reach, why} - `why` the reason for a new lay, None when continued."""
    import candles
    import candle_store as cs
    import dataset_query as dq
    size = str(size)
    ds = dq._load()
    mx = ds["matrix"]
    if mx is None:
        raise RuntimeError("the world matrix is not built yet")
    cal = XT.Calendar.xnys()
    facts = _hold_facts(ds["built"], hold)
    names = universe_names(ds)
    inputs = _inputs_of(facts, set(names))
    code = _cube_code()
    look = cs.Look()                                                       # the store as this pass finds it, before anything of it is read: what is written after is the next pass's
    final = candles.reached_through(size, names, ds, look=look)            # THE WORLD LAYS ONLY THE CANDLES ITS RECORDS REACH (2026-11-07)
    j = cube_json(size)
    j.parent.mkdir(parents=True, exist_ok=True)
    a0 = int(mx["starts"][0])
    in_names = set(names)
    with fileio.FileLock(j.with_suffix(".lock")):
        C = cube(size)
        why = _why_anew(C, size, names, final, code, cal)
        moved = {}
        under = j.with_suffix(".laying.json")                                 # A LAY SURVIVES A RESTART (2026-11-04: a lay of 3000 s beside a landing an hour would never finish): how far a new file over a standing cube has come, beside it
        if why is not None:
            span_end = XT.horizon(cal)                                       # through the calendar's end: room for every slot it knows
            sl = XT.slots(cal, a0, span_end, size, EVERY_PART)
            starts = np.array([s for s, _e in sl], dtype=np.int64)
            ends = np.array([e for _s, e in sl], dtype=np.int64)
            cap = len(names) + max(64, len(names) // ROOM)
            was = fileio.read_json(under) if under.exists() else None
            if was is not None and (was["laid_from"]["code"] != code or was["starts"] != starts.tolist() or was["ends"] != ends.tolist() or not (j.parent / was["file"]).exists()
                                    or len(set(names) - set(was["names"])) > was["shape"][0] - len(was["names"])):
                was = None
            built = time.strftime("%Y-%m-%dT%H:%M:%S")
            if was is not None:                                               # the lay a restart stopped, continued: the rows it finished stand, each read again only if its inputs or its candles moved since
                mm = np.memmap(j.parent / was["file"], dtype=np.float64, mode="r+", shape=tuple(was["shape"]))
                dg = _digest_map(j.parent / was["file"], tuple(was["shape"]), "r+")
                rm = _Reading(j.parent / was["file"], was["shape"][0])
                state = dict(was, facts_built=facts["built"])
                again = {t for t in names if was["laid"].get(t) != inputs.get(t)}
                row_w = {t: i for i, t in enumerate(was["names"])}
                moved = _to_read_again([(t, row_w[t]) for t in names if t not in again and t in was["laid"]], rm, was["read_from"], size, a0, int(was["reach"]), ds, ends, look)
                log(f"the universes' cube at {size}: {why} - continuing the lay in {was['file']}: {len(was['laid'])} names laid, {len(again)} to go")
            else:
                file = j.parent / (UNIVERSES_SET + "~" + built.replace("-", "").replace(":", "") + ".bin")
                n_ = 0
                while file.exists():                                          # A NEW FILE EACH LAY: nothing maps it yet, so its name is its own (two lays in a second: the second named apart)
                    n_ += 1
                    file = file.with_name(file.stem.split("-")[0] + "-%d.bin" % n_)
                room = room_for(cap, len(starts), j.parent)
                if not room["fits"]:
                    raise NoRoom("a lay here needs %.0f GB and the disk has %.0f GB free, %.0f GB of it the machine's room: not started" % (room["needs"] / 1e9, room["free"] / 1e9, room["reserve"] / 1e9))
                mm = np.memmap(file, dtype=np.float64, mode="w+", shape=(cap, len(starts), len(FIELDS)))
                dg = _digest_map(file, (cap, len(starts)), "w+")
                rm = _Reading(file, cap, new=True)
                state = {"size": size, "set": UNIVERSES_SET, "parts": list(EVERY_PART), "shape": [cap, len(starts), len(FIELDS)], "names": [], "laid": {},
                         "starts": starts.tolist(), "ends": ends.tolist(), "reach": a0, "file": file.name, "built": built, "read_from": None,
                         "laid_from": {"code": code}, "facts_built": facts["built"]}
                again = set(names)
                log(f"the universes' cube at {size}: {why} - laying {len(names)} names x {len(starts)} slots ({XT.wall(a0)} .. {XT.wall(span_end)}), room for {cap - len(names)} more")
        else:
            starts, ends = C["starts"], C["ends"]
            mm = np.memmap(j.parent / C["file"], dtype=np.float64, mode="r+", shape=C["cube"].shape)
            dg = _digest_map(j.parent / C["file"], C["cube"].shape, "r+")
            rm = _Reading(j.parent / C["file"], C["cube"].shape[0])
            state = {"size": size, "set": UNIVERSES_SET, "parts": list(EVERY_PART), "shape": list(C["cube"].shape), "names": list(C["names"]), "laid": dict(C["laid"]),
                     "starts": starts.tolist(), "ends": ends.tolist(), "reach": C["reach"], "file": C["file"], "built": C["built"], "read_from": C["read_from"],
                     "laid_from": {"code": code}, "facts_built": facts["built"], "brought": C.get("brought")}
            again = {t for t in names if t not in C["laid"] or C["laid"][t] != inputs.get(t)}
            moved = _to_read_again([(t, C["row"][t]) for t in names if t not in again], rm, C["read_from"], size, a0, int(C["reach"]), ds, ends, look)
        if C is not None and (why is not None or moved or any(t in C["laid"] for t in again) or C.get("facts_built") != facts["built"]):
            R.began()                                                         # a laid cell restated: a row laid or read again, the cube laid anew over the one that served, or newer facts
        for t in names:
            if t not in state["names"]:
                state["names"].append(t)
        row_of = {t: i for i, t in enumerate(state["names"])}
        old_reach = int(state["reach"])
        reach = int(ends[np.searchsorted(ends, final, side="right") - 1]) if final >= int(ends[0]) else a0   # the end of the last slot ended by the store's final moment
        done = {"laid": 0, "again": 0, "moved": 0, "continued": 0, "lacking": 0, "reach": reach, "why": why}
        prev = C["laid"] if C is not None else {}
        order = ([t for t in names if t in again and t in prev] + [t for t in names if t in again and t not in prev]   # the rows laid whole: the ones the cube on disk held first (their files exist: seconds), the ones it lacked last (the archive asked)
                 + [t for t in names if t not in again and (reach > old_reach or t in moved)])
        pending = set(again)                                                  # the rows not yet laid whole in this call: not listed laid in a json written along the way
        t_start = t_json = time.time()
        for k, t in enumerate(order):
            said(k, len(order), "names")
            whole = t in again
            lo = a0 if whole else (min(old_reach, int(starts[moved[t]])) if t in moved else old_reach)
            jlo, jhi = int(np.searchsorted(starts, lo, side="left")), int(np.searchsorted(ends, reach, side="right"))
            if jhi <= jlo:
                if whole:
                    state["laid"][t] = inputs[t]                            # nothing settled yet to lay: whole by construction
                continue
            with candles.lacking() as q:
                cols, rd = _cells_of(t, size, lo, reach, EVERY_PART, ds)
            if q.lacked:
                done["lacking"] += 1
                state["laid"].pop(t, None)                                  # read through the accessor until the archive holds it whole
                pending.discard(t)
                continue
            r = row_of[t]
            if state["read_from"] is None:                                    # a new lay's first row, read whole from the facts' start: the first trading day every whole read reads
                state["read_from"] = int(rd[0])
            _remember(rm, r, rd, state["read_from"], starts, jlo)
            on = (cols["start"] >= starts[jlo]) & (cols["start"] <= starts[jhi - 1])   # the accessor answers every candle overlapping [lo, reach); the cube holds those begun in it
            if not on.all():
                cols = {kk: v[on] for kk, v in cols.items()}
            block = np.full((jhi - jlo, len(FIELDS)), np.nan)
            lay(starts[jlo:jhi], cols["start"], cols, block)
            mm[r, jlo:jhi, :] = block
            dg[r, jlo:jhi] = _digests(block[None], starts[jlo:jhi], FIELDS)[0] + (dg[r, jlo - 1] if jlo else np.uint64(0))
            if whole:
                mm[r, jhi:, :] = np.nan
                done["again" if (why is None and C is not None and t in C["laid"]) else "laid"] += 1
                state["laid"][t] = inputs[t]
                pending.discard(t)
            else:
                done["moved" if t in moved else "continued"] += 1
            held = why is not None and C is not None and not set(C["laid"]) <= set(state["laid"])   # a new lay over a cube on disk: that cube serves until this one holds every name it had laid
            if time.time() - t_json > JSON_EVERY:                           # a long lay: the names laid so far serve (while the cube on disk still holds names this one lacks, they wait beside it, for a restart to continue) - whole rows through the new reach, continued rows through the old one until all are
                mm.flush()
                dg.flush()
                rm.flush()
                fileio.write_json(under if held else j, dict(state, laid={t_: h_ for t_, h_ in state["laid"].items() if t_ not in pending}, reach=reach if why is not None else old_reach))
                t_json = time.time()
                log(f"  {size} {k + 1}/{len(order)} ({time.time() - t_start:.0f}s)")
        said(len(order), len(order), "names")
        mm.flush()
        dg.flush()
        rm.close()
        del mm, dg
        state["reach"] = reach
        stands = why is None and not order and bool(C.get("brought")) and dict(state, brought=None) == dict(fileio.read_json(j), brought=None)
        if not stands:                                                         # the json moves when what it says does: every reader takes a cube whose json moved for another one (cube, holder_version)
            state["brought"] = time.strftime("%Y-%m-%dT%H:%M:%S")
            fileio.write_json(j, state)
        if under.exists():
            under.unlink()
        if why is not None:
            gone = sweep_cubes(j)
            if gone:
                log(f"  swept {', '.join(gone)}")
    return done


def _why_anew_now(size, look=None):
    import candles
    import dataset_query as dq
    ds = dq._load()
    names = universe_names(ds)
    return _why_anew(cube(size), size, names, candles.reached_through(size, names, ds, look=look), _cube_code(), XT.Calendar.xnys())


def held_cubes(folder):
    """THE SIZES A WORLD HOLDS A UNIVERSES' CUBE AT: every size folder under `folder` whose universes' json stands (the one walk of a world's folders,
    _size_folders, over any world - this one's or the answering release's, which a candidate's pass lays the same of)."""
    return sorted(z for z, p in _size_folders(folder).items() if (p / (UNIVERSES_SET + ".json")).exists())


def cube_laid(size):
    """WHETHER THIS WORLD'S UNIVERSES' CUBE AT `size` IS LAID, AS ITS READERS READ IT (cube(): the loader held_rows, cube_slots and the matrix read
    through; `laid`: the names they are answered for) -> {unlaid: None when the cube is whole (its lay ended: `brought`) and continuable by this code
    (laid by it, _why_anew none) - its continuation to the records' reach, as each slot ends, is the routine of the pass that keeps it, never a
    judgement of it; else the words why; names: its rows; lacking: the rows its lay left unlaid (a name whose settled sessions the archive still
    lacks - candles.lacking - read through the accessor until they come: a state the store put it in, said, never a reason it is not laid)}."""
    C = cube(size)
    if C is None:
        return {"unlaid": "not laid yet", "names": 0, "lacking": 0}
    lacking = sum(1 for t in C["names"] if t not in C["laid"])
    if not C.get("brought"):
        return {"unlaid": "laying (%d of %d names laid)" % (len(C["laid"]), len(C["names"])), "names": len(C["names"]), "lacking": lacking}
    why = _why_anew_now(size)
    return {"unlaid": None if why is None else "laid anew: %s" % why, "names": len(C["names"]), "lacking": lacking}


def _size_of_folder(name):
    """The size a folder's name says (size_folder), or None."""
    count, _, word = name.partition("-")
    try:
        return XT.size_named(count, word) if count.isdigit() else None
    except ValueError:
        return None


def _size_folders(world=None):
    """THE ONE WALK OF A WORLD'S FOLDERS (this one's, or `world`), size -> its folder: a folder naming no size is no size's, for whoever walks."""
    out = {}
    world = location() if world is None else Path(world)
    for p in world.iterdir() if world.exists() else ():
        z = _size_of_folder(p.name)
        if p.is_dir() and z is not None:
            out[z] = p
    return out


def _bytes_back(q):
    """What removing this name gives the disk: the file's bytes when it is its last name, nothing while another stands (2026-11-05: a sweep said 47.0 GB given back while the old name held every byte)."""
    st = q.stat()
    return st.st_size if st.st_nlink == 1 else 0


def _cube_work(asked, log):
    """THE WORK THE CUBES ASK FOR, by what each is now: (those whole and current, continued where they stand; those that stand and must be laid anew, the old one served until the new holds its names; first lays, one asked for or one begun, whose json is the fact that it was wanted; folders whose cube files are nobody's). Within each THE FEWEST CANDLES FIRST (2026-11-04: in the alphabet's order a first lay of 47 GB stood fifty minutes in front of lays of a minute): what can come current soonest does."""
    import candle_store as cs
    import dataset_query as dq
    if not location().exists():
        return [], [], [], []
    mx = dq._load()["matrix"]
    if mx is None:
        log("the universes' cubes: the world matrix is not built yet")
        return [], [], [], []
    folders = _size_folders()
    for z in asked:
        folders.setdefault(z, size_folder(z))
    stand, anew, first, nobody = [], [], [], []
    look = cs.Look()                                          # one look at the store for every size
    for z, p in folders.items():
        j = p / (UNIVERSES_SET + ".json")
        if not j.exists():
            (first if z in asked else nobody).append(z)
        elif not fileio.read_json(j).get("brought"):
            first.append(z)
        elif _why_anew_now(z, look) is None:
            stand.append(z)
        else:
            anew.append(z)
    cal = XT.Calendar.xnys()
    a0, b0 = int(mx["starts"][0]), int(mx["ends"][-1])
    fewest = lambda zs: sorted(zs, key=lambda z: XT.count(cal, a0, b0, z, EVERY_PART))
    return fewest(stand), fewest(anew), fewest(first), nobody


def _keep_each(sizes, log, step, piece):
    """keep_cube'd in turn, each size a piece of its caller's work under way (piece(work, step): a context yielding its said(done, total,
    unit) - BORN WITH ITS STEP, so no reader of the work under way meets a piece that does not say what it does; begun as the size is taken,
    ended as it is done or raised); a failure is logged and the next size taken."""
    out = {}
    for z in sizes:
        t0 = time.time()
        try:
            with piece("the universes' cube at %s" % z, step(z)) as p:
                r = keep_cube(z, log=log, said=p.said)
            out[z] = r
            log(f"the universes' cube at {z}: {r['laid']} laid, {r['again']} laid again, {r['continued']} continued, {r['lacking']} lacking, through {XT.wall(r['reach'])} in {time.time() - t0:.0f}s")
        except Exception as ex:
            out[z] = refusal.refused(str(ex)[:200])
            log(f"the universes' cube at {z}: {type(ex).__name__}: {str(ex)[:160]}")
    return out


def bring_up_cubes(asked=(), log=print, piece=_unsaid):
    """EVERY CUBE WHOLE AND CURRENT, CONTINUED (the data refresh, once the world stands). A LAY NEVER HOLDS A CONTINUATION (2026-11-04: from 17:28 every chart read cubes hours old because the loop was laying one nobody read yet): a first lay, and a lay anew over a cube that stands, are lay_cubes', in a thread of its own, so a continuation waits on nothing of them. NO READER, NO CUBE: a cube's files no json names and no one asks for are swept, saying the disk given back."""
    stand, _anew, _first, nobody = _cube_work(asked, log)
    for z in nobody:
        p = size_folder(z)
        back = {q.name: _bytes_back(q) for q in p.glob(UNIVERSES_SET + "*") if q.suffix in (".bin", ".cells", ".read")}
        gone = sweep_cubes(p / (UNIVERSES_SET + ".json"))
        if gone:
            log(f"the universes' cube at {z}: no json and no one asks - swept {', '.join(gone)}, {sum(back[n] for n in gone) / 1e9:.1f} GB given back")
        if not any(p.iterdir()):
            p.rmdir()                                         # no cube, no folder: the walk finds none and a menu reads a lay that would come
    return _keep_each(stand, log, lambda z: "continuing", piece)


def lay_cubes(asked=(), log=print, piece=_unsaid):
    """THE LAYS, one at a time, beside the loop that continues the others (bring_up_cubes): first those over a cube that stands and is read, then the first lays. The cube that stands serves until the new one holds its names (ONE VERSION allows nothing else: it is read whole or not at all); a lay's rows finished survive a restart. Once whole and current a cube is the other loop's."""
    _stand, anew, first, _nobody = _cube_work(asked, log)
    return _keep_each(anew + first, log, lambda z: "laying anew" if z in anew else "laying from nothing", piece)


def name_sizes():
    """THE SIZES A NAME'S CANDLES ARE READY TO BE READ AT (sizes_held's "name"): the store's sizes, those kept from them, and the calendar's
    units of no fixed length (a week, a month) - every one built from the records as they come."""
    import candle_store as cs
    return set(cs.sizes()) | set(cs.kept_sizes()) | {"1" + u for u, x in XT.UNITS.items() if x.length is None}


@functools.lru_cache(maxsize=None)
def _finest(sizes, a0, b0):
    """`sizes` the finest first: by how many candles of each the moments [a0, b0) hold (the calendar's count over every part) - a pure
    reading of the three, kept by them (it cost sizes_held a millisecond at every ask: every line's records asked it)."""
    cal = XT.Calendar.xnys()
    return tuple(sorted(sizes, key=lambda z: -XT.count(cal, a0, b0, z, EVERY_PART)))


def sizes_held():
    """WHAT THE WORLD HOLDS AT WHICH SIZE (2026-11-04, the page's size menus come from it, never a list), each the finest first: {"name": ready to read for a name: the store's sizes, those kept from them, those made of trading days; "cube": a universes' cube whole; "laying": a first lay under way, its names so far serving}.
    ONE READ PER MAKING (kept.making_memo, 2026-12-16): every line a making reads or keys a kept stage by (rank.records, breadth.records, group_facts' records - kept.line_id asks one for each piece) is built over the sizes the making read first, so the folders and cubes are looked at once for the making, never once per piece; outside a making, read at each ask."""
    import kept
    memo = kept.making_memo()
    got = memo.get(("the world's sizes",)) if memo is not None else None
    if got is None:
        got = _sizes_held_now()
        if memo is not None:
            memo[("the world's sizes",)] = got
    return got


def _sizes_held_now():
    """The world's sizes (sizes_held) as its folders and cubes stand now."""
    import dataset_query as dq
    mx = dq._load()["matrix"]
    a0, b0 = int(mx["starts"][0]), int(mx["ends"][-1])
    finest = lambda zs: list(_finest(tuple(sorted(zs)), a0, b0))
    name = name_sizes()
    whole, laying = [], []
    for z in _size_folders():
        C = cube(z)
        if C is not None:
            (whole if C.get("brought") else laying).append(z)
    return {"name": finest(name), "cube": finest(whole), "laying": finest(laying)}


def cube_states():
    """WHAT A READ OF A UNIVERSE WOULD DO AT EACH SIZE THE WORLD HOLDS (2026-11-05, for the menu's words: they come from the fact and never promise a lay that will not start), by the disk's own numbers: {size: {"state": "held" | "laying"}, or the numbers of room_for with "state": "would lay" | "does not fit"}."""
    import dataset_query as dq
    ds = dq._load()
    cal = XT.Calendar.xnys()
    a0, end = int(ds["matrix"]["starts"][0]), XT.horizon(cal)     # as a lay counts its slots: through the calendar's end
    held = sizes_held()
    rows = len(universe_names(ds))
    rows += max(64, rows // ROOM)
    out = {}
    for z in held["name"]:
        if z in held["cube"] or z in held["laying"]:
            out[z] = {"state": "held" if z in held["cube"] else "laying"}
        else:
            room = room_for(rows, XT.count(cal, a0, end, z, EVERY_PART), location())
            out[z] = dict(room, state="would lay" if room["fits"] else "does not fit")
    return out


def _cube_order_selftest(chk):
    """The two loops through hand folders: each takes what is its own, by what the cube is now, the fewest candles first, whatever their names sort as. A want's note."""
    import dataset_query as dq
    import scratch
    cal = XT.Calendar.xnys()
    a0, b0 = XT.stretches(cal, [("2026-01-05", "2026-03-31")])[0]
    was_world, was_keep, was_load, was_why, was_wants = globals()["WORLD"], globals()["keep_cube"], dq._load, globals()["_why_anew_now"], dict(WANTS)
    stand, lays = [], []
    said = []
    with scratch.block() as tmp:
        fold = lambda z: Path(tmp) / ("%d-%s" % XT.named(z))
        for z, d in (("1h", {"brought": "x"}), ("1D", {"brought": "x"}), ("1M", {"brought": "x"}), ("4h", {"brought": "x"}), ("1W", {"brought": "x"}), ("2h", {}), ("3h", {})):
            fold(z).mkdir()
            fileio.write_json(fold(z) / (UNIVERSES_SET + ".json"), dict(d, size=z, file=UNIVERSES_SET + "~first.bin"))        # 2h, 3h: a first lay part done: its json says it was wanted
        fold("7h").mkdir()
        (fold("7h") / (UNIVERSES_SET + "~20260101T000000.bin")).write_bytes(b"x" * 8)   # a cube's files no json names and no one asks for
        (fold("7h") / (UNIVERSES_SET + "~20260101T000000.cells")).write_bytes(b"x" * 8)
        (fold("7h") / "@world~20260101T000000.bin").write_bytes(b"x" * 8)
        fold("4m").mkdir()
        (fold("4m") / (UNIVERSES_SET + "~20260101T000000.bin")).write_bytes(b"x" * 8)        # a lay asked for, not yet its first json: not nobody's
        try:
            globals()["WORLD"], dq._load = Path(tmp), lambda: {"matrix": {"starts": np.array([a0]), "ends": np.array([b0])}}
            laid_by_older_code = {"4h", "1W"}
            globals()["_why_anew_now"] = lambda z, look=None: "the builder changed" if z in laid_by_older_code else None
            globals()["keep_cube"] = lambda size, log=print, said=None: (stand.append(size), {"laid": 0, "again": 0, "continued": 0, "lacking": 0, "reach": a0})[1]
            bring_up_cubes(("4m", "15m"), log=said.append)
            left_files = sorted(q.name for q in fold("7h").iterdir())
            asked_kept = (fold("4m") / (UNIVERSES_SET + "~20260101T000000.bin")).exists()
            globals()["keep_cube"] = lambda size, log=print, said=None: (lays.append(size), {"laid": 0, "again": 0, "continued": 0, "lacking": 0, "reach": a0})[1]
            lay_cubes(("4m", "15m"), log=said.append)
            lays_seen = list(lays)
            # a cube dropped: its json moved aside, its files go and the bytes are said
            d_9h = fold("9h")
            d_9h.mkdir()
            fileio.write_json(d_9h / (UNIVERSES_SET + ".json"), {"brought": "x", "size": "9h", "file": UNIVERSES_SET + "~one.bin"})
            with open(d_9h / (UNIVERSES_SET + "~one.bin"), "wb") as f_x:
                f_x.truncate(2 * 10 ** 9)
            (d_9h / (UNIVERSES_SET + "~one.cells")).write_bytes(b"digests")
            (d_9h / (UNIVERSES_SET + ".json")).rename(d_9h / (UNIVERSES_SET + ".json.dropped"))
            dropped = []
            bring_up_cubes((), log=dropped.append)
            drop_gone = [q.name for q in d_9h.iterdir() if q.suffix in (".bin", ".cells", ".json")] == []
            # a second name stands: the sweep says nothing given back and the bytes stand; a name a process maps is not swept and says no bytes
            d_14h, d_16h = fold("14h"), fold("16h")
            for d_x in (d_14h, d_16h):
                d_x.mkdir()
                with open(d_x / (UNIVERSES_SET + "~one.bin"), "wb") as f_x:
                    f_x.truncate(2 * 10 ** 9)
            os.link(d_14h / (UNIVERSES_SET + "~one.bin"), Path(tmp) / "a second name")
            unlink_was = Path.unlink

            def refused_unlink(self, missing_ok=False):
                if self.parent == d_16h:
                    raise PermissionError("a process maps it")
                return unlink_was(self, missing_ok=missing_ok)
            Path.unlink = refused_unlink
            said_second = []
            try:
                bring_up_cubes((), log=said_second.append)
            finally:
                Path.unlink = unlink_was
            bytes_honest = (Path(tmp) / "a second name").stat().st_size == 2 * 10 ** 9 and any("at 14h" in x and "0.0 GB given back" in x for x in said_second) and not d_14h.exists()
            refused_said = (d_16h / (UNIVERSES_SET + "~one.bin")).exists() and not any("at 16h" in x for x in said_second)
            (d_16h / (UNIVERSES_SET + "~one.bin")).unlink()
            d_16h.rmdir()
            _CUBES["13h"] = (1.0, {"a": "map"})
            let_go = cube("13h") is None and "13h" not in _CUBES
            # a folder naming no size is no size's; two sizes the old names could not tell apart are two locations
            (Path(tmp) / "13-parsec").mkdir()
            (Path(tmp) / "not a size").mkdir()
            apart = size_folder("1m") != size_folder("1M") and size_folder("1m").name.lower() != size_folder("1M").name.lower()
            # the disk's own numbers
            usage_was = shutil.disk_usage
            shutil.disk_usage = lambda _p: type("U", (), {"free": 200 * 10 ** 9})()
            room_a, room_b = room_for(3000, 10 ** 6, tmp), room_for(10, 10 ** 6, tmp)
            shutil.disk_usage = usage_was
            was_members, was_load_m, made_m, said_m = globals()["members_of"], dq._load, [], []
            globals()["members_of"] = lambda ds_, kind_, floor_: made_m.append(kind_)
            keep_members(log=said_m.append)
            members_all = made_m == list(dq.UNIVERSES) and len(said_m) == 1
            made_m.clear()
            dq._load = lambda: {"matrix": None}
            keep_members(log=said_m.append)
            members_none = not made_m and len(said_m) == 1
            globals()["members_of"], dq._load = was_members, was_load_m
            n_lays = len(lays)
            lay_cubes(("1m",), log=said.append)
            both_laid = "1m" in lays[n_lays:] and fold("1M").exists()
            WANTS.clear()
            want("a size")
            want("a size")
            note = dict(WANTS.get("a size") or {})
            import candle_store as cs_h
            was_cube, was_sizes, was_kept = globals()["cube"], cs_h.sizes, cs_h.kept_sizes
            try:
                whole_h, laying_h = ["1h", "1D"], ["2h"]
                globals()["cube"] = lambda z: {"brought": "x"} if z in whole_h else ({} if z in laying_h else None)
                dq._load = lambda: {"matrix": {"starts": np.array([a0]), "ends": np.array([b0])}, "recs": [], "secs": []}
                was_names, was_room_fn = globals()["universe_names"], globals()["room_for"]
                globals()["universe_names"] = lambda ds_: ["a name"] * 100
                globals()["room_for"] = lambda rows_, slots_, f_: {"needs": rows_ * slots_, "free": 10 ** 7, "reserve": 0, "fits": rows_ * slots_ <= 10 ** 7}
                cs_h.sizes, cs_h.kept_sizes = (lambda arch=None: ["1m", "1D"]), (lambda root=None, arch=None: ["5m"])
                held = sizes_held()
                states_h = cube_states()
                globals()["universe_names"], globals()["room_for"] = was_names, was_room_fn
            finally:
                globals()["cube"], cs_h.sizes, cs_h.kept_sizes = was_cube, was_sizes, was_kept
            # A SIZE THAT FAILS COSTS ONLY ITSELF: its failure said as the reply's words and the next size taken, each a piece begun and ended
            pieces_f, said_f = [], []

            @contextlib.contextmanager
            def piece_f(work, step=None):
                pieces_f.append(("begun", work))
                try:
                    yield _Unsaid()
                finally:
                    pieces_f.append(("ended", work))

            def keep_f(size, log=print, said=None):
                if size == "first":
                    raise RuntimeError("a lay that fails (rigged)")
                return {"laid": 1, "again": 0, "continued": 0, "lacking": 0, "reach": a0}
            globals()["keep_cube"] = keep_f
            out_f = _keep_each(["first", "second"], said_f.append, lambda z: "continuing", piece_f)
            chk("A SIZE THAT FAILS COSTS ONLY ITSELF: its failure said as the reply's words, logged, and the next size laid - each size a piece begun and ended, the failed one too",
                "rigged" in str(out_f.get("first")) and out_f.get("second", {}).get("laid") == 1 and len(said_f) == 2
                and pieces_f == [("begun", "the universes' cube at first"), ("ended", "the universes' cube at first"), ("begun", "the universes' cube at second"), ("ended", "the universes' cube at second")], (out_f, said_f, pieces_f))
        finally:
            globals()["WORLD"], globals()["keep_cube"], dq._load, globals()["_why_anew_now"] = was_world, was_keep, was_load, was_why
            WANTS.clear()
            WANTS.update(was_wants)
    chk("THE CUBES WHOLE AND CURRENT keep the loop, fewest candles first; a lay anew and a first lay part done are none of theirs", stand == ["1M", "1D", "1h"], stand)
    chk("...THE LAYS the other: those over a cube that stands first, then first lays asked for or begun, each the fewest candles first", lays_seen == ["1W", "4h", "3h", "2h", "15m", "4m"], lays_seen)
    chk("NO READER, NO CUBE: a cube's files with no json and no one asking are swept, saying the disk given back; another set's files stay, and an asked lay's before its first json", left_files == ["@world~20260101T000000.bin"] and asked_kept and any("given back" in x for x in said), (left_files, said))
    chk("TWO SIZES THE OLD NAMES COULD NOT TELL APART ARE TWO LOCATIONS: a lay refuses no size for its name", both_laid and apart, (both_laid, apart))
    chk("WHAT THE WORLD HOLDS AT WHICH SIZE: a name the store's, the kept and those made of trading days; a cube whole; a first lay under way; each the finest first", (held["name"], held["cube"], held["laying"]) == (["1m", "5m", "1D", "1W", "1M"], ["1h", "1D"], ["2h"]), held)
    chk("...AND WHAT A READ THERE WOULD DO, by the disk's own numbers, the same words at every size: held, or a lay that fits, or one that does not with its numbers", states_h["1D"] == {"state": "held"} and states_h["1m"]["state"] == "does not fit" and states_h["1M"]["state"] == "would lay" and states_h["1m"]["needs"] > states_h["1m"]["free"], states_h)
    import subjects as SJ_
    chk("...THE REAL STATES REACH THE MENU'S WORDS (the set's rig hands them in): every state a read can be in has its words, the numbers in them", all(SJ_._cube_says(s) for s in states_h.values() if s["state"] != "held") and all("%.1f" % (s["needs"] / 1e9) in SJ_._cube_says(s) for s in states_h.values() if "needs" in s), [SJ_._cube_says(s) for s in states_h.values() if s["state"] != "held"])
    chk("A LAY THAT WOULD NOT LEAVE THE MACHINE ROOM DOES NOT FIT: the bytes it needs against the free space, less the reserve", not room_a["fits"] and room_a["needs"] == 3000 * 10 ** 6 * (8 * len(FIELDS) + 16) and room_b["fits"], (room_a, room_b))
    chk("A CUBE DROPPED, its json moved aside: its files go and the sweep says the disk given back", drop_gone and any("at 9h" in x and "2.0 GB given back" in x for x in dropped), (drop_gone, dropped))
    chk("EVERY UNIVERSE'S MEMBERSHIP MADE BEFORE A READER ASKS: each universe once; with no world yet, none", members_all and members_none, (members_all, members_none))
    chk("THE BYTES SAID ARE THE BYTES BACK: with a second name standing the sweep says none given back and the bytes stand; a name a process maps is not swept and says no bytes; a last name's removal says them (the cube dropped above)", bytes_honest and refused_said, (bytes_honest, refused_said, said_second))
    chk("...AND THE READER LETS GO OF ITS MAP: a process holds no cube whose json is gone, or its files could never be swept", let_go, let_go)
    chk("A WANT IS A NOTE IN THIS PROCESS: who asked, the moment, the process and the job; no file anywhere", note.get("pid") == os.getpid() and "at" in note and "job" in note, note)


def _days_of(mx, width, a, b):
    """THE KEPT TRADING DAYS A STRETCH [a, b) TOUCHES: (v0, v1) the days it holds in the cube, (k0, k1) the days whose membership stands for it, among the `width` days this world holds: at least one, and a slot past
    them takes the last it holds (the facts do not hold those days yet; a world as of a moment holds the days closed by that moment, not the whole cube's: a stretch ending on a day not closed asked for a day it has no membership of)."""
    v0 = int(np.searchsorted(mx["ends"], a, side="right"))                       # the kept trading days the stretch holds: the first ending after a ..
    v1 = int(np.searchsorted(mx["starts"], b, side="left"))                      # .. up to the first starting at or after b - none when the stretch begins no slot (AN EMPTY STRETCH IS AN EMPTY MATRIX, 2026-11-03)
    k0 = min(v0, width - 1)
    return v0, v1, k0, max(k0 + 1, min(v1, width))


def _view_slots(mx, a, b):
    """THE KEPT CUBE'S SLOTS A VIEW OF IT HOLDS OVER [a, b): those begun in it, the one rule at every size (XT.slots). A slot begun before
    the stretch is no part of it, however much of it the stretch covers: its cell is the whole candle, so a stretch beginning inside it - a
    matrix split at a moment inside a candle - would hold what came before that moment again, and what came after it. The slots it touches
    say whose membership stands for it. -> (w0, w1), w1 >= w0."""
    w0 = int(np.searchsorted(mx["starts"], a, side="left"))
    return w0, max(w0, int(np.searchsorted(mx["starts"], b, side="left")))


def begins(mx, a, size, parts):
    """WHERE A STRETCH BEGINS IN THE WORLD, ONE OWNER (THE WORLD BEGINS AT ITS FIRST MOMENT, 2026-12-15): the later of `a` and where the
    candle of this size holding the world's first moment (the kept matrix's first start) begins - so the slots begun from here to the
    stretch's end are its slots that end after that moment: a slot ended by it is none of the world's, one holding it is kept whole. The
    kept cube's view agrees by construction (its slots begin at that moment); matrix lays its built slots from here and fit counts from here."""
    return max(int(a), XT.slot_floor(XT.Calendar.xnys(), int(mx["starts"][0]), size, parts))


def fit(ds, kind, floor, size, a, b, parts, ids=None):
    """What the matrix of the set at `size` over [a, b) would be, without building it: (names, slots, bytes, view) - the names in the set
    on any trading day the stretch touches, the slots of the one cut, the cube's bytes (a view of the kept cube costs none). `ds`: the
    world it is laid from (dataset_query._load(), the world as it stands; world_at(t), the world as known at a moment), handed in by the
    reader that owns the moment (2026-10-26)."""
    mx = ds["matrix"]
    if mx is None:
        raise RuntimeError("the world matrix is not built yet")
    a, b = int(a), int(b)
    _v0, _v1, k0, k1 = _days_of(mx, len(mx["starts"]) if ids is not None else members_of(ds, kind, floor).shape[1], a, b)
    n = len([t for t in ids if t in ds["by_t"]]) if ids is not None else int(members_of(ds, kind, floor)[:, k0:k1].any(axis=1).sum())   # the names in the set on any trading day the stretch touches
    if size == mx["size"]:
        w0, w1 = _view_slots(mx, a, b)
        return n, w1 - w0, 0, True
    m = XT.count(XT.Calendar.xnys(), begins(mx, a, size, parts), b, size, parts)   # the slots matrix lays: from where the stretch begins in the world (begins)
    C = cube(size)                                                            # the universes' cube at this size holding every name whole: a view (the slots' identity the matrix checks itself)
    if C is not None and b <= C["reach"]:
        names = [t for t in ids if t in ds["by_t"]] if ids is not None else [ds["recs"][i]["t"] for i in np.flatnonzero(members_of(ds, kind, floor)[:, k0:k1].any(axis=1))]
        if all(t in C["laid"] for t in names):
            return n, m, 0, True
    return n, m, n * m * len(FIELDS) * 8, False


def matrix(ds, kind, floor, size, a, b, parts, ids=None, flow=False):
    """THE MATRIX OF A SET AT A SIZE OVER [a, b) (moments, nanoseconds), LAID FROM THE WORLD `ds` (dataset_query._load(), the world as
    it stands, or world_at(t), the world as known at a moment - handed in by the reader that owns the moment, never fetched here;
    2026-10-26): `kind` / `floor` the set (dq.umask's universes: sp500, sp500macro, expanded, world, full) or `ids` a named list (the
    watchlist, a benchmark - their own cells, member or not); `parts` the parts of the trading day the candles lie in; `flow`: with each
    candle's money-flow volume and its lit volume (the accessor's flow columns). The kept size: a view of the kept cube; another size whose
    universes' cube holds every name asked whole over the stretch: a view of that cube (2026-11-03, a stretch reaching past its reach read
    as one with the rest built); any other: built through the accessor (settled candles) and kept in memory, keyed by the world's own
    identity - and the size marked wanted (want: the data refresh lays its cube)."""
    return _matrix(ds, kind, floor, size, a, b, parts, ids, flow, True)


def identity(ds, kind, floor, size, a, b, parts, ids=None):
    """THE SAME READ, ITS IDENTITY WITHOUT ITS CELLS: matrix's names, slots and membership over the same pieces, each name's identity in
    the cells' place - read_ids and set_id of it, through its last slot, are those of matrix's own answer. What a key asks: who wants to
    know only whether what it read has moved builds no candle to find out (_NameReads.ids). A value asked of it is refused."""
    return _matrix(ds, kind, floor, size, a, b, parts, ids, False, False)


def _matrix(ds, kind, floor, size, a, b, parts, ids, flow, cells_too):
    """matrix (cells_too) and identity: one cut of the stretch, one frame, one read of a name."""
    import candles
    mx = ds["matrix"]
    if mx is None:
        raise RuntimeError("the world matrix is not built yet")
    a, b = int(a), int(b)
    final = laid_through(ds, size)                                              # how far this world holds the candles of this size
    stamp = None
    if b > final:                                                               # THE WORLD AS ITS DATA REACHES (2026-11-01): past that moment the stretch is what the market's data reaches by b (candles.known_by) - a candle nothing of which has come is not laid - kept by the reply it was read from
        reach, stamp = candles.known_by(b)
        b = max(a, reach)
    kept_end = int(mx["ends"][-1])
    s_end = XT.slot_at(XT.Calendar.xnys(), b - 1, size, parts)
    if s_end is not None and a < s_end[0] and s_end[0] < b < s_end[1]:          # THE CANDLE THE STRETCH ENDS IN, AS IT STANDS THERE (2026-10-14): the whole candles before it kept under their own key, that one built for the ask through the accessor (cut at b - a past moment, or the clock: the live row)
        return Joined(_matrix(ds, kind, floor, size, a, s_end[0], parts, ids, flow, cells_too), _matrix(ds, kind, floor, size, s_end[0], b, parts, ids, flow, cells_too))
    kept_end = int(mx["ends"][-1])
    if a < kept_end < b:                                                        # a stretch reaching past the kept cube's end: the settled stretch kept under its own key, the tail built for the ask - read as one (Joined)
        return Joined(_matrix(ds, kind, floor, size, a, kept_end, parts, ids, flow, cells_too), _matrix(ds, kind, floor, size, kept_end, b, parts, ids, flow, cells_too))
    first_open = XT.slot_floor(XT.Calendar.xnys(), final, size, parts)         # the first candle the store can still write begins at the start of the slot holding that moment, or at it between slots
    if a < first_open < b:                                                      # the final candles kept under their own key, the rest built for the ask - read as one (Joined)
        return Joined(_matrix(ds, kind, floor, size, a, first_open, parts, ids, flow, cells_too), _matrix(ds, kind, floor, size, first_open, b, parts, ids, flow, cells_too))
    C = cube(size) if not flow else None                                       # THE UNIVERSES' CUBE AT THIS SIZE (2026-11-03)
    key = (kind, float(floor), size, tuple(parts), a, b, tuple(ids) if ids is not None else None, bool(flow), ds["mtime"], holder_version(ds, size), stamp,
           tuple(None if U is None else U.key() for U in (mx.get("units"), (C or {}).get("units"))))   # the cube it views (a new lay is a new file: a view of the old one is never served for it), and the reply the candles the store can still write were read from
    hit = _KEPT.get(key)
    if hit is not None and (cells_too or hit.view):                             # built cells are kept by the world's version, an identity by what the store answers now: only a view of a cube says its own
        return hit
    cal = XT.Calendar.xnys()
    v0, v1, k0, k1 = _days_of(mx, len(mx["starts"]) if ids is not None else members_of(ds, kind, floor).shape[1], a, b)
    if ids is None:                                                             # the set: the records in it on any trading day the stretch touches, their membership per day sliced from the one fact
        MB = members_of(ds, kind, floor)[:, k0:k1]
        keep = np.nonzero(MB.any(axis=1))[0]
        recs = [ds["recs"][i] for i in keep]
        member1 = np.ascontiguousarray(MB[keep]).reshape(len(recs), k1 - k0)
    else:                                                                       # A LIST CHOSEN BY NAME HOLDS EVERY NAME AT EVERY SLOT: no first or last day decides it - a slot where a name has no candle holds no value of it, and what has no information enters no calculation
        recs = [ds["by_t"][t] for t in ids if t in ds["by_t"]]
        member1 = np.ones((len(recs), k1 - k0), dtype=bool)
    names = [m["t"] for m in recs]
    if C is not None and a < C["reach"] < b:                                   # a stretch reaching past the cube's reach: what it holds read from it, the rest built - read as one
        return Joined(_matrix(ds, kind, floor, size, a, C["reach"], parts, ids, flow, cells_too), _matrix(ds, kind, floor, size, C["reach"], b, parts, ids, flow, cells_too))
    if size == mx["size"] and not flow and b <= int(mx["ends"][-1]) and (s_end is None or b >= s_end[1]):   # the kept size over kept days, the end a candle boundary: a view of the kept cube, nothing copied (an end inside a candle: that candle built as it stands there, below) (a stretch reaching past them - the session under way - is built through the accessor, whose store holds the feed's tail)
        rows = np.array([mx["row"][m["t"]] for m in recs], dtype=np.int64)
        w0, w1 = _view_slots(mx, a, b)                                         # the view's slots: the kept cube's begun in the stretch - none for an empty stretch, none begun before it
        M = Matrix(kind, floor, size, tuple(parts), a, b, names, mx["starts"][w0:w1], mx["ends"][w0:w1], FIELDS, mx["cube"], rows, w0, member1[:, np.clip(np.arange(w0, w1), k0, k1 - 1) - k0], np.arange(w0, w1), True, digests=mx.get("digests"), units=mx.get("units"))
    else:
        sl = XT.slots(cal, begins(mx, a, size, parts), b, size, parts)       # the slots begun in [a, b) (the one rule, 2026-10-14): the candle holding b among them, built as it stands there - from where the stretch begins in the world (begins: THE WORLD BEGINS AT ITS FIRST MOMENT, a slot ended by then none of it, as on the kept cube's view)
        starts = np.array([s_ for s_, _e in sl], dtype=np.int64)
        ends = np.array([e_ for _s, e_ in sl], dtype=np.int64)
        kept = np.clip(np.searchsorted(mx["starts"], starts, side="right") - 1, k0, max(k0, k1 - 1)) if len(starts) else np.zeros(0, dtype=np.int64)   # each slot's trading day in the kept matrix; a trading day the facts do not hold yet carries the last held one's membership
        member = member1[:, kept - k0] if (k1 > k0 and len(starts)) else np.zeros((len(recs), len(starts)), dtype=bool)
        at = cube_serves(C, names, starts, ends, b)
        if at is not None:                                             # THE UNIVERSES' CUBE HOLDS EVERY NAME ASKED WHOLE, EVERY SLOT ASKED ONE OF ITS OWN: a view of it, nothing read
            M = Matrix(kind, floor, size, tuple(parts), a, b, names, starts, ends, FIELDS, C["cube"], at[0], 0, member, kept, True, cols=at[1], digests=C.get("digests"), units=C.get("units"))
        else:
            if C is None and ids is None and not flow and b <= final and len(starts):
                want(size)                                             # no cube at this size yet, and a stretch inside what the world holds with slots asked: the data refresh lays one. A READ FOR NAMED IDS MARKS NOTHING: it needs those names' candles, not the universe
            R = _NameReads(ds, C, names, size, a, b, parts, starts, ends, flow)
            if not cells_too:
                return Identified(kind, floor, size, tuple(parts), a, b, names, starts, ends, R.fields, member, kept, R.ids())
            cells = np.full((len(recs), len(starts), len(R.fields)), np.nan)
            R.ahead(names)
            import derivations as _dv
            for i, t in enumerate(names):
                if not len(starts):
                    break                                                  # a stretch no slot begins in: an empty matrix, nothing read
                _dv.tick(i, len(names))                                    # the asking job's cancellation stops the build here
                R.read(t, cells[i])
            M = Matrix(kind, floor, size, tuple(parts), a, b, names, starts, ends, R.fields, cells, None, 0, member, kept, False)
    if b > final and stamp is None:
        return M                                                               # candles the store can still write, read from no reply: built for the ask
    return _KEPT.put(key, M)


def floor_mask(cal, starts, ends, close, shares, floor, look=LOOK, min_obs=MIN_OBS):
    """THE LIQUIDITY FLOOR OVER SLOTS (a trading day its unit): for each slot, the median of a trading day's dollars (its close x
    its shares) over the last `look` trading days ended by the slot's end (none until `min_obs` are in) >= floor. `starts` / `ends` the
    slots (moments), `close` / `shares` the name's values per slot (NaN none). Bool per slot."""
    import pandas as pd
    unit_s, unit_e = XT.span_many(cal, starts, "1D")               # the calendar unit each slot lies in
    uniq, inv = np.unique(unit_s, return_inverse=True)
    dollars = np.full(len(uniq), np.nan)
    unit_end = np.zeros(len(uniq), dtype=np.int64)
    for g in range(len(uniq)):
        sel = np.flatnonzero(inv == g)
        unit_end[g] = unit_e[sel[0]]
        c = close[sel]
        v = shares[sel]
        ok = ~np.isnan(c)
        if ok.any() and not np.isnan(v[ok]).all():
            dollars[g] = float(c[ok][-1]) * float(np.nansum(v[ok]))
    med = pd.Series(dollars).rolling(look, min_periods=min_obs).median().to_numpy()
    verdict = med >= floor
    k = np.searchsorted(unit_end, ends, side="right") - 1          # the last unit ended by the slot's end
    return np.where(k >= 0, verdict[np.maximum(k, 0)], False)


# ---------------------------------------------------------------- staleness and the build -------------------------------------------
SESSIONS = "the store's sessions"
LEDGER = "the identity ledger"


def _sources():
    """The stores whose statements about one company the records carry (_said), by the words a person reads of them -> {words: folder}. Asked, never kept: a rig names other folders."""
    return {"the releases": paths.EARN, "the filings": paths.QUARTERS, "the reference statements": paths.REF}


def _sessions_held(root=None):
    """The whole market's sessions as the store holds them now -> {session: the frame it was taken in from} (candle_store.market_state)."""
    import candle_store
    import ingest
    return dict(candle_store.market_state(CUT[0], ingest.places(root)[1])["held"])


def _reads(root=None, settled=False):
    """WHAT THE FACTS' BUILD READS, AS IT STANDS NOW, one form for every source -> {the source in words: {a name in it: which version of it stands}}:
    the index's list, the split feed and the sources' statements by the disk's word of each file (factstore.words: each is written only when what it
    says moved), the store's sessions by the frame each was taken in from. The code and the curated facts in git are the location's own name
    (builder), and in the facts (`code`); the identity ledger by what it says of each ticker (identity.says): asked again and answered the same, it has not
    moved. `settled`: who reads the files next
    lets the disk's tick pass once where one was written within it, so what it reads is under the word it keeps."""
    import identity as idn
    files = {"the index's list": (paths.INDEX_LIST, lambda n: n.endswith(".json")), "the split feed": (root or paths.INGEST, lambda n: n == "splits_feed.json"), **{w: (folder,) for w, folder in _sources().items()}}
    out = {w: factstore.words(*x) for w, x in files.items()}
    if settled and any(factstore.YOUNG in word for names in out.values() for word in names.values()):
        time.sleep(fileio.TICK / 1e9)
        out = {w: factstore.words(*x) for w, x in files.items()}
    return {**out, LEDGER: idn.says(), SESSIONS: _sessions_held(root)}


def _moved(facts, now, root=None):
    """WHAT MOVED OF WHAT THESE FACTS WERE BUILT FROM: what stands beside them (reads_path) against `now` (_reads) -> {source: {name: what is known
    of its move}}, {} when nothing did; None when what they were built from is not known (nothing beside them, or it speaks of other facts). A file
    moved when its word did; a session when what the facts read of it (PRICED) is not what its frame said then (candle_store.market_restated)."""
    import candle_store
    import ingest
    try:
        said = fileio.read_json(reads_path())
    except (FileNotFoundError, ValueError):
        return None
    if said["facts"] != facts["built"]:
        return None
    was, out = said["read"], {}
    for source, names in now.items():
        if source == SESSIONS:
            arch, store = ingest.places(root)[:2]
            out[source] = candle_store.market_restated(CUT[0], was[source], PRICED, arch, store)
        else:
            out[source] = {n: None for n in sorted(set(names) | set(was[source])) if names.get(n) != was[source].get(n)}
    return {source: names for source, names in out.items() if names}


FIELD_WORDS = {"o": "open", "h": "high", "l": "low", "c": "close", "v": "volume", "vw": "average price", "n": "trade count"}


def _sessions_said(moved):
    """A store's sessions that moved (candle_store.market_restated) in words: which, in what, for how many names."""
    def one(d, x):
        if isinstance(x, str):
            return "%s %s" % (d, x)
        parts = ["the %s of %s restated for %d name%s" % (", ".join(FIELD_WORDS[f] for f in x["fields"]), d, x["names"] - x["came"] - x["gone"], "" if x["names"] - x["came"] - x["gone"] == 1 else "s")] if x["fields"] else []
        return ", ".join(parts + ["%d name%s %s %s" % (x[k], "" if x[k] == 1 else "s", w, d) for k, w in (("came", "came into"), ("gone", "left")) if x[k]])
    return _first([one(d, x) for d, x in sorted(moved.items(), reverse=True)], "; ")


def _first(said, between, most=3):
    return between.join(said[:most]) + (" and %d more" % (len(said) - most) if len(said) > most else "")


def _moved_said(what):
    """What moved of what the facts were built from (_moved) in the words a person reads."""
    out = []
    for source, names in what.items():
        if source == SESSIONS:
            out.append(_sessions_said(names))
        elif source in _sources() or source == LEDGER:
            out.append("%s of %d name%s moved (%s)" % (source, len(names), "" if len(names) == 1 else "s", _first([paths.fact_ticker(n) for n in names], ", ")))
        else:
            out.append("%s moved" % source)
    return "; ".join(out)


def _world_matrix():
    """The world matrix's json: the one cube stale() judges."""
    return matrix_json(CUT[0], SET)


def read_now(root=None):
    """WHAT stale() COMPARES, AS IT STANDS NOW -> a value equal at two moments exactly when nothing it compares moved between them: each source the
    facts are built from as an id of what stands in it (_reads), the newest session the archive holds (a reply laid into no file yet moves nothing else), and the clock at the cut
    this code lays its matrix at (CUT) - the end of the last candle ended by now (candles.last_ended: what the records reach moves when that
    passes, with no file moved), whether a matrix stands or not. A process that made a world from what it read compares this before and after."""
    import candles
    import ingest
    return dict({source: hashlib.sha256(json.dumps(names, sort_keys=True).encode()).hexdigest()[:16] for source, names in _reads(root).items()},
                archive=ingest.store_status(root)["through"], clock=candles.last_ended(*CUT))


def _sessions_laid(held, ends):
    """THE SESSIONS A MATRIX'S CELLS ARE LAID FROM: of the store's (`held`: _sessions_held), those through the last of its slots (`ends`)."""
    return {d: i for (d, i), (a, _b) in zip(held.items(), _spans(held)) if len(ends) and a < int(ends[-1])}


def stale(root=None):
    """What must be rebuilt, the first of the two that is owed: the facts (_facts_owed), else the world matrix (_matrix_owed); None when current."""
    return _facts_owed(root) or _matrix_owed()


def _facts_owed(root=None):
    """('facts', why) when the facts are missing or cannot be read, the code that builds them changed (with the curated facts in git it reads: a confirmed correction, a succession), what
    they were built from is not known, or any of it is not what it was (_moved: the index's list, the split feed, a source's statements, the prices the store holds of a session); None when current."""
    try:
        facts = load_facts()
    except FileNotFoundError:
        return ("facts", "no facts yet")
    except ValueError as e:
        return ("facts", "the facts file cannot be read (%s)" % e)
    if facts.get("code") != _facts_code():
        return ("facts", "the builder changed")
    what = _moved(facts, _reads(root), root)
    if what is None:
        return ("facts", "what they were built from is not known")
    if what:
        return ("facts", _moved_said(what))
    return None


def _matrix_owed():
    """('matrix', why), against the facts that stand, when the world matrix is missing, belongs to other facts, a session it is laid from was restated in any field (a volume moves a cell and no
    fact), or its last candle is no longer where its records reach (_laid_end:
    a candle seen through since, or a reach stepped back), or a laying of it stopped after it began restating (stopped: the clock says under
    way until its next laying); None when current."""
    import candle_store
    import ingest
    facts = load_facts()
    j = _world_matrix()
    if not j.exists():
        return ("matrix", "no world matrix yet")
    cur = fileio.read_json(j)
    if cur.get("facts_built") != facts["built"]:
        return ("matrix", "the matrix belongs to older facts")
    import dataset_query as dq
    if int(cur["ends"][-1]) != _laid_end(facts, dq.identity_of(cube_inputs(facts)), cur["size"], tuple(cur["parts"])):
        return ("matrix", "its records reach moved from its last candle")
    now, laid = _sessions_laid(_sessions_held(), cur["ends"]), cur["sessions"]
    if now != laid:
        arch, store = ingest.places()[:2]
        again = {d: x for d, x in candle_store.market_restated(CUT[0], laid, FIELDS, arch, store).items() if d in now or d in laid}
        if again:
            return ("matrix", _sessions_said(again))
    if stopped(j):
        return ("matrix", "a laying that restated it stopped before it said it ended")   # its next laying ends the mark (the clock's: restated)
    return None


def build(log=print, progress=None, fetch=None, root=None, holds=lambda *names: True):
    """The facts when stale, then the world matrix at 1D when stale (holds, paths.holds: what this process writes - one that does not hold the cache
    asks nothing and writes none of it, one that does not hold the store lays none of its files: build_facts). Returns what stands: names (the securities), through, coverage (the
    facts' - the ones built now or the ones on disk), and the matrix built when it was."""
    out = {}
    location().mkdir(parents=True, exist_ok=True)
    with fileio.FileLock(location() / "build.lock", wait=None):                     # ONE WRITER, wherever this runs: a reader needs none (it finds a new world by the json's stat on its next ask)
        s = _facts_owed(root)
        if s is not None:
            r = restate(log, root)
            if r is not None:
                out["restated"] = r
                s = _facts_owed(root)
        if s is not None:
            log(f"facts: {s[1]} - building")
            f = build_facts(root=root, log=log, fetch=fetch, progress=progress, holds=holds)
            out["built_facts"] = True
        f = load_facts()
        out.update(names=len(f["securities"]), through=f["through"], coverage=f["coverage"])
        s = _matrix_owed()                                                     # asked by itself: a source that moved again while the facts were built owes them their next pass, and the matrix follows the ones that stand now
        if s is not None:
            log(f"matrix: {s[1]} - building")
            out["matrix"] = build_matrix(CUT[0], SET, parts=CUT[1], log=log, progress=progress)
        gone = sweep_unnamed(f["built"])
        if gone:
            log("swept " + ", ".join(gone))
    return out


def ask_due(until, fetch=None, root=None, ident_root=None, progress=None, holds=lambda *names: True):
    """THE TICKERS ONLY DUE, ASKED WHO THEY ARE NOW (identity.ask_due), none begun after the moment `until` -> its {due, asked, left, errors}; None where there is no time
    left. Nothing waits for it: the facts that stand took them on trust, and an answer that says something else is what the next build reads."""
    import identity as idn
    import ingest
    if time.time() >= until:
        return None
    with fileio.FileLock(location() / "build.lock", wait=None):                     # the ledger's one writer, as a build is
        sessions = ingest.sessions(root)
        at = {d: j for j, d in enumerate(sessions)}
        closes_by = _priced(sessions, root, lambda *_: None, holds)[0]
        return idn.ask_due({t: (_Traded(sessions, at, jx), cl) for t, (jx, cl) in closes_by.items()}, fetch or ingest.Polygon(), sessions, until, root=ident_root, progress=progress)


# ---------------------------------------------------------------- rigs --------------------------------------------------------------
def _provenance_selftest(sample=400):
    """THE PROVENANCE RIG on the built facts - one source per field, asserted, not believed: name / type / shares / sic / cik == the ref/
    record's (or null without one) for every sampled holder; gics == the constituents table's for names it lists, null elsewhere; a security that no
    longer holds its ticker carries none of the holder's eps / earnings / gics; no market cap and no sector in the file; the stretches,
    splits, memberships and releases are moments (whole nanoseconds), each stretch's start before its end; a life begins at a moment and
    is open to the right exactly when the security holds its ticker and the reference lists it on an exchange (reference.listed)
    (Sealed Air, taken private in April 2026, ended); coverage counts agree."""
    import random
    import dataset_meta as dm
    import sp500_universe as spu
    src = HERE.read_text(encoding="utf-8")
    col = "Secur" + "ity"
    assert (col + '"]') not in src and ("'" + col + "']") not in src, "world.py indexes the CSV name column"
    facts = load_facts()
    recs = facts["securities"]
    sectors = set(spu.members_frame()["GICS Sector"])
    rng = random.Random(7)
    picks = rng.sample(recs, min(sample, len(recs))) + [r for r in recs if r["holder"] and r["stretches"][-1][0] in ("AAPL", "SPCX", "BRK-B", "GLD", "SEE")]
    fails = []
    for r in picks:
        t = r["t"]
        label = r["stretches"][-1][0]
        if "mcap" in r or "sector" in r:
            fails.append(f"{t}: the facts carry a derived field")
        for key in ("stretches", "sp"):
            for st in r[key]:
                a, b = (st[1], st[2]) if key == "stretches" else (st[0], st[1])
                if not (isinstance(a, int) and isinstance(b, int) and a < b):
                    fails.append(f"{t}: {key} not a stretch of moments: {st}")
        if any(not isinstance(x[0], int) for x in r["split_moments"]) or any(not isinstance(x, int) for x in r["earn"]):
            fails.append(f"{t}: a split or a release that is not a moment")
        life = r["life"]
        if not (isinstance(life[0], int) and (life[1] is None or (isinstance(life[1], int) and life[0] < life[1] <= facts["span"][1]))):
            fails.append(f"{t}: a life that is not a stretch of moments open to the right or ended inside the facts' span: {life}")
        if not r["holder"]:
            if life[1] is None:
                fails.append(f"{t}: a security whose ticker a later one carries has a life open to the right")
            if r.get("eps") is not None or r.get("earn") or r.get("gics") is not None:
                fails.append(f"{t}: a security that no longer holds its ticker carries the holder's eps / earnings / gics")
            continue
        ref = reference.record(label, since=r["stretches"][-1][1])
        if ref is not None and ref["active"] is not False:             # a live listing's facts are its reference's; any other's the ledger's answers, by date
            cs = dm.company_shares(ref.get("weighted_shares"), ref.get("class_shares"))
            want = {"name": ref.get("name"), "type": ref.get("type"), "sic": ref.get("sic"), "cik": ref.get("cik"),
                    "shares": float(cs) if cs else None, "class_shares": float(ref["class_shares"]) if ref.get("class_shares") else None}
            for k, v in want.items():
                if r.get(k) != v:
                    fails.append(f"{t}: {k} = {r.get(k)!r}, ref says {v!r}")
        if (life[1] is None) != (ref is None or reference.listed(ref)):
            fails.append(f"{t}: the life is {'open' if life[1] is None else 'ended'} but the reference record says {ref!r}")
        if r.get("gics") is not None and r["gics"] not in sectors:
            fails.append(f"{t}: gics = {r.get('gics')!r}, a sector the list does not name")
    cov = facts.get("coverage") or {}
    for k in ("shares", "type", "gics", "sic", "eps"):
        n = sum(1 for r in recs if r.get(k) is not None)
        if cov.get(k) != n:
            fails.append(f"coverage[{k}] = {cov.get(k)}, records say {n}")
    for f in fails[:10]:
        print("FAIL", f)
    print(("PASS  " if not fails else "FAIL  ") + f"the facts' provenance: one source per field, every stretch a stretch of moments, a life open while the listing is active ({len(picks)} names checked)")
    return not fails


def _relaid_selftest(chk):
    """A ROW LAID AGAIN IS READ FROM THE STORE, NEVER FROM THE CUBE IT IS LAID INTO, through the real keep_cube, the real accessor and a
    scratch store of hand minutes (no stand-in for a read): two names' minutes over three trading days, the universes' cube laid at two
    sizes over them; then a split enters the facts for one name and the cube is kept again. Its row must be what a cube laid fresh from
    the same store and the new facts holds - cell for cell, digest for digest - the other name not read again, and a reader after it reads
    the split's candles. The same rule at each size."""
    import json as _json
    import scratch
    import candles
    import candle_store as cs
    import candles_archive as arc
    import dataset_query as dq
    import ingest
    import paths as _p
    import polygon_fetch as pf
    cal = XT.Calendar.xnys()
    G = globals()
    sizes = [XT.size_named(4, "hour"), XT.size_named(1, "hour")]
    days = [d for d in cal.dates if d >= "2024-03-04"][:4]
    week, after = days[:3], days[3]
    split_day = week[-1]
    ms = 1_000_000
    hhmm = ("08:00", "09:30", "10:45", "12:15", "14:00", "15:59", "17:30")       # every part of the trading day
    high, low = 900.0, 100.0                                                  # the split name's price before and after its split
    factor = low / high                                                       # the split's factor, as its prices say it
    asked_at = XT.et(after, "02:00")                                          # the archive asked once every day of the week settled
    now = XT.et(after, "03:00")

    def bars(nm, d):
        base = (high if d < split_day else low) if nm == "S" else 50.0
        return [{"t": XT.et(d, hm) // ms, "o": base, "h": base * 1.01, "l": base * 0.99, "c": base * (1 + 0.001 * i), "v": 1000.0 + i, "vw": base, "n": 10}
                for i, hm in enumerate(hhmm)]

    def facts_of(splits, s_through=None, s_holds=True):
        life0, end_ = int(XT.parts_ns(cal, week[0])[0]), int(XT.parts_ns(cal, week[-1])[3])
        s_end = end_ if s_through is None else int(XT.parts_ns(cal, s_through)[3])    # where S's ticker reaches: its newest priced session
        return {"built": "rig-relaid-%d-%s-%s" % (len(splits), s_through, s_holds), "span": [life0, end_],
                "securities": [{"t": nm, "holder": s_holds or nm != "S", "stretches": [[nm, life0, s_end if nm == "S" else end_]], "split_moments": list(splits) if nm == "S" else [], "life": [life0, None]} for nm in ("A", "S")]}

    sl = XT.stretches(cal, [(d, d) for d in week])
    st = np.array([s_ for s_, _e in sl], dtype=np.int64)
    en = np.array([e_ for _s, e_ in sl], dtype=np.int64)

    def world_of(facts):
        by_t = dq.identity_of(cube_inputs(facts))["by_t"]
        mx = {"size": candles.DATASET_SIZE, "starts": st, "ends": en, "cube": np.zeros((2, len(st), len(FIELDS))), "row": {"A": 0, "S": 1}}
        return {"matrix": mx, "by_t": by_t, "recs": list(by_t.values()), "dates": list(week), "built": facts["built"], "mtime": facts["built"]}

    td = Path(scratch.folder(prefix="orchard-relaid-"))
    state = {}
    reads = []
    real = (_p.ARCHIVE, _p.DERIVED, dq._load, XT.now, XT.frozen, candles._held, ingest.live_tail, candles.read_reading, G["load_facts"], G["universe_names"], G["WORLD"])
    plain_rows, plain_read = candles.rows, candles.read_reading

    def counted_rows(sid, *a, **k):                                           # every read the laying makes, by name (the read itself the real one)
        reads.append(sid)
        return plain_read(sid, *a, **k)

    def asked(*a, **k):
        raise RuntimeError("the rig's store asked the archive or the feed: %r" % (a,))

    def keep(size, world_dir):
        G["WORLD"] = world_dir
        _CUBES.clear()
        return keep_cube(size, log=lambda *_: None)

    def row_of(size, world_dir, nm):                                          # the name's laid cells and digests through the cube's reach
        G["WORLD"] = world_dir
        _CUBES.clear()
        C = cube(size)
        j = int(np.searchsorted(C["ends"], C["reach"], side="right"))
        r = C["row"][nm]
        return np.array(C["cube"][r, :j, :]), np.array(C["digests"][r, :j]), C
    out = {}
    try:
        _p.ARCHIVE, _p.DERIVED = td / "archive", td / "derived"
        candles._held, ingest.live_tail = asked, asked
        XT.frozen = lambda: False
        XT.now = lambda: XT.moment(now)
        for nm in ("A", "S"):
            arc.add({"size": cs.archive_size(candles.FINEST), "scope": nm, "url": "rig", "asked": {"from": week[0], "to": week[-1]}, "asked_at": asked_at // XT.NS,
                     "got_at": asked_at // XT.NS, "pages": [_json.dumps({"results": [b for d in week for b in bars(nm, d)]}).encode()]})
        before, split = facts_of([]), facts_of([[int(XT.parts_ns(cal, split_day)[0]), factor]])
        G["load_facts"] = lambda built=None: state["facts"]
        hold_was = G["_hold_facts"]; G["_hold_facts"] = lambda built, hold: G["load_facts"](built)        # the facts stood in memory: the hold is its read (the hold has its own rig)
        G["universe_names"] = lambda ds_: ["A", "S"]
        dq._load = lambda: state["ds"]
        candles.read_reading = counted_rows
        for z in sizes:
            kept_dir, fresh_dir = td / ("kept-%d" % len(out)), td / ("fresh-%d" % len(out))
            state["facts"], state["ds"] = before, world_of(before)
            first = keep(z, kept_dir)
            cells0, _dg0, _C0 = row_of(z, kept_dir, "S")
            state["facts"], state["ds"] = split, world_of(split)
            n0 = len(reads)
            again = keep(z, kept_dir)
            read_again = list(reads[n0:])
            cells1, dg1, C1 = row_of(z, kept_dir, "S")
            other1 = row_of(z, kept_dir, "A")[0]
            fresh = keep(z, fresh_dir)
            cells_f, dg_f, _Cf = row_of(z, fresh_dir, "S")
            stale_dir = td / ("stale-%d" % len(out))                          # THE MACHINE'S CUBE: S's row as it stood before the split, stamped with the split's inputs, laid by older code
            state["facts"], state["ds"] = before, world_of(before)
            keep(z, stale_dir)
            jd = fileio.read_json(cube_json(z))
            jd["laid"]["S"], jd["laid_from"] = _inputs_of(split)["S"], {"code": "an older builder"}
            fileio.write_json(cube_json(z), jd)
            state["facts"], state["ds"] = split, world_of(split)
            anew = keep(z, stale_dir)
            cells_n, dg_n, _Cn = row_of(z, stale_dir, "S")
            reach = {}
            for holds_ in (True, False):                                      # S'S TICKER REACHES ONE SESSION FURTHER, nothing else: S holding it (its label open) and not (bounded)
                open_dir, open_fresh = td / ("open-%d-%s" % (len(out), holds_)), td / ("open-fresh-%d-%s" % (len(out), holds_))
                short_, long_ = facts_of([], week[-2], holds_), facts_of([], None, holds_)
                state["facts"], state["ds"] = short_, world_of(short_)
                keep(z, open_dir)
                cells_s = row_of(z, open_dir, "S")[0]
                state["facts"], state["ds"] = long_, world_of(long_)
                n1 = len(reads)
                reached = keep(z, open_dir)
                read_reached = list(reads[n1:])
                cells_r, dg_r, _Cr = row_of(z, open_dir, "S")
                keep(z, open_fresh)
                cells_rf, dg_rf, _Crf = row_of(z, open_fresh, "S")
                reach[holds_] = {"done": {k_: reached[k_] for k_ in ("again", "moved")}, "read": read_reached,
                                 "laid_other": not np.array_equal(cells_s, cells_rf, equal_nan=True),   # whether the further end lays other cells
                                 "right": np.array_equal(cells_r, cells_rf, equal_nan=True) and np.array_equal(dg_r, dg_rf)}
            G["WORLD"] = kept_dir
            _CUBES.clear()
            reader = plain_rows("S", z, int(C1["starts"][0]), int(C1["reach"]), candles.EVERY_PART)
            vc = FIELDS.index("c")
            lay_c = cells_f[:, vc][~np.isnan(cells_f[:, vc])]
            out[z] = {"first": first, "again": again, "fresh": fresh, "read_again": read_again, "anew": anew["why"],
                      "anew_right": np.array_equal(cells_n, cells_f, equal_nan=True) and np.array_equal(dg_n, dg_f),
                      "reach": reach,
                      "moved": not np.array_equal(cells0, cells_f, equal_nan=True),          # the split moved the row: a rig whose two lays agree would prove nothing
                      "as_before": np.array_equal(cells1, cells0, equal_nan=True),          # the row written back as it stood
                      "cells": np.array_equal(cells1, cells_f, equal_nan=True), "digests": np.array_equal(dg1, dg_f),
                      "other": np.array_equal(other1, row_of(z, fresh_dir, "A")[0], equal_nan=True),
                      "reader": np.array_equal(np.asarray(reader["c"]), lay_c) and len(lay_c) > 0,
                      "split_read": bool(np.nanmax(np.asarray(reader["c"])) < (high + low) / 2 < np.nanmax(cells0[:, vc]))}   # every candle at the price after the split; before it, the raw ones
    except Exception as ex:
        import traceback
        out["error"] = "%s: %s %s" % (type(ex).__name__, ex, traceback.format_exc()[-600:])
    finally:
        (_p.ARCHIVE, _p.DERIVED, dq._load, XT.now, XT.frozen, candles._held, ingest.live_tail, candles.read_reading, G["load_facts"], G["universe_names"], G["WORLD"]) = real
        G["_hold_facts"] = hold_was
        _CUBES.clear()
    for z in sizes:
        o = out.get(z)
        if o is None:
            chk("A ROW LAID AGAIN IS READ FROM THE STORE (%s): the rig ran" % z, False, out.get("error"))
            continue
        chk("A ROW LAID AGAIN IS READ FROM THE STORE, NEVER FROM THE CUBE IT IS LAID INTO (%s): a split entered the facts for S, the cube kept again -> S's row laid again "
            "and alone (the other name not read again), its cells and digests those of a cube laid fresh from the same store and the new facts" % z,
            o["first"]["why"] == "no cube yet" and o["again"]["why"] is None and o["again"]["again"] == 1 and o["read_again"] == ["S"] and o["moved"]
            and o["cells"] and o["digests"] and o["other"] and not o["as_before"],
            {k: o[k] for k in ("again", "read_again", "moved", "as_before", "cells", "digests", "other")})
        chk("...a reader after it (the accessor, no world handed in) reads the split's candles from the cube (%s)" % z, o["reader"] and o["split_read"], {k: o[k] for k in ("reader", "split_read")})
        chk("...A CUBE LAID BY OLDER CODE WITH A ROW STANDING WRONG UNDER ITS NEW INPUTS COMES RIGHT BY THE RULE (%s): the builder changed, laid anew, S's row that of the fresh cube" % z,
            o["anew"] == "the builder changed" and o["anew_right"], {k: o[k] for k in ("anew", "anew_right")})
        op, bd = o["reach"][True], o["reach"][False]
        chk("THE END OF AN OPEN LABEL IS NO INPUT (%s): S holds its ticker and lives, its ticker reaches one session further and nothing else -> the read takes the label as open, "
            "so no cell moved; its row is neither laid again nor read again, and is what a cube laid fresh holds" % z,
            op["done"] == {"again": 0, "moved": 0} and op["read"] == [] and not op["laid_other"] and op["right"], op)
        chk("...AN END THAT BOUNDS THE READ IS ONE (%s): S no longer holds its ticker, so its last label ends where it ends - the further end lays other cells, and its row is laid again "
            "whole, alone, cell and digest those of a cube laid fresh" % z,
            bd["done"]["again"] == 1 and bd["read"] == ["S"] and bd["laid_other"] and bd["right"], bd)


def _reading_selftest(chk):
    """A ROW NAMES WHAT IT READ, through the real store, the real accessor, the matrix and the universes' cube, the fix log silenced at
    every write (log_fix a no-op) - over three names' minutes (each name's own frames, a kept size built from them) and over the whole
    market's replies (one frame a session for every name, brought up through refresh_market: f): (a) the newest session taken in empty
    then returned in full; (b) one session of one name replaced by others of the same count; (c) a pass with nothing moved; (g) a session
    read from behind (the pack holds it, the files not yet), then the bring-up that writes it: no row read again; (d) after every step
    both keepers and a cube laid fresh into an empty folder agree cell for cell; THE ACCESSOR'S SEAM after every step: the reading asked
    without a row equals the one answered with the rows, a change moves its own day's identity and no other's, a stretch ending at no
    candle's end is refused; (e) a lay a restart stopped, a session of a finished row changed meanwhile: the rows finished stand, that one
    is read again from that session, the rest laid."""
    for market in (False, True):
        _rig_reading(chk, market)


def _rig_reading(chk, market):
    import json as _json
    import scratch
    import candles
    import candle_store as cs
    import candles_archive as arc
    import dataset_query as dq
    import ingest
    import paths as _p
    cal = XT.Calendar.xnys()
    G = globals()
    z = XT.size_named(1, "day") if market else XT.size_named(1, "hour")
    kind = "the whole market's replies at %s" % z if market else "each name's minutes, kept at %s" % z
    days = [d for d in cal.dates if d >= "2024-03-04"][:6]
    hhmm = ("08:00", "09:30", "10:45", "12:15", "14:00", "15:59", "17:30")
    names = ("A", "B", "C")
    when = {"t": XT.et(days[3], "20:00")}                                     # the machine's clock: moved as sessions land
    ms = 1_000_000

    def bars(nm, d, base=50.0):
        if market:
            return [{"T": nm, "t": XT.parts_ns(cal, d)[2] // ms, "o": base, "h": base * 1.01, "l": base * 0.99, "c": base + 1, "v": 1000.0, "vw": base, "n": 10}]
        return [{"t": XT.et(d, hm) // ms, "o": base, "h": base * 1.01, "l": base * 0.99, "c": base + i, "v": 1000.0 + i, "vw": base, "n": 10} for i, hm in enumerate(hhmm)]

    def add(d, by_name):                                                      # the frames of one session, asked once it settled: one for every name (the market's), or one a name
        at = XT.et(cal.dates[cal.index(d) + 1], "02:00") // XT.NS
        frames = [("@market", [c for nm in names for c in by_name.get(nm, [])])] if market else [(nm, c) for nm, c in by_name.items()]
        for scope, cands in frames:
            arc.add({"size": cs.archive_size(z if market else candles.FINEST), "scope": scope, "url": "rig", "asked": {"from": d, "to": d}, "asked_at": at, "got_at": at,
                     "pages": [_json.dumps({"results": cands}).encode()]})
    life0, end_ = int(XT.parts_ns(cal, days[0])[0]), int(XT.parts_ns(cal, days[-1])[3])
    facts = {"built": "rig-reading", "span": [life0, end_], "securities": [{"t": nm, "holder": True, "stretches": [[nm, life0, end_]], "split_moments": [], "life": [life0, None]} for nm in names]}
    by_t = dq.identity_of(cube_inputs(facts))["by_t"]
    td = Path(scratch.folder(prefix="orchard-reading-"))
    real = (_p.ARCHIVE, _p.DERIVED, dq._load, XT.now, XT.frozen, candles._held, ingest.live_tail, cs.log_fix, cs._rows_in, G["load_facts"], G["universe_names"], G["WORLD"],
            G["_cube_code"], G["_cells_of"], G["JSON_EVERY"])
    reads = []
    rows_in = cs._rows_in

    def counted(fh, h, t0, t1):                                               # every row the store reads, by file
        got = rows_in(fh, h, t0, t1)
        reads.append((h.get("scope"), h.get("size"), 0 if got is None else len(got)))
        return got

    def asked(*a, **k):
        raise RuntimeError("the rig's store asked the archive or the feed: %r" % (a,))
    out = {}
    world_ = {"by_t": by_t}

    def bring():                                                              # the refresh process: every file brought up (the log silent)
        if market:
            cs.refresh_market(z)
            return
        for nm in names:
            for sz in [candles.FINEST, z]:
                cs.refresh(sz, nm)

    def both(step, brought=True):                                             # a pass of both keepers, and a cube laid fresh; their cells by name; the accessor's two readings
        if brought:
            bring()
        n0 = len(reads)
        G["WORLD"] = td / "kept"
        _CUBES.clear()
        c0 = restated()
        mx_r = build_matrix(z, "rigset", log=lambda *_: None)
        k_r = keep_cube(z, log=lambda *_: None)
        got = {"reads": reads[n0:], "mx": mx_r, "cube": k_r, "clock": (c0, restated())}
        _CUBES.clear()
        b_ = got["b"] = int(cube(z)["reach"])                                # the readings over the stretch the cube holds
        n1 = len(reads)
        got["asked"] = {nm: candles.reading(nm, z, life0, b_, world_) for nm in names}
        got["asked_rows"] = len(reads) - n1
        got["answered"] = {nm: candles.read_reading(nm, z, life0, b_, EVERY_PART, world_)[1] for nm in names}
        mx = load_matrix(z, "rigset")
        C = cube(z)
        jc = int(np.searchsorted(C["ends"], C["reach"], side="right"))
        G["WORLD"] = td / ("fresh-%s" % step)
        _CUBES.clear()
        keep_cube(z, log=lambda *_: None)
        F = cube(z)
        cells = lambda Q, r, j_: np.array(Q[r, :j_, :])
        m_ = len(mx["starts"])
        got["agree"] = all(np.array_equal(cells(mx["cube"], mx["row"][nm], m_), cells(C["cube"], C["row"][nm], m_), equal_nan=True)
                           and np.array_equal(cells(C["cube"], C["row"][nm], jc), cells(F["cube"], F["row"][nm], jc), equal_nan=True) for nm in names) and m_ == jc and F["reach"] == C["reach"]
        got["c"] = {nm: cells(C["cube"], C["row"][nm], jc)[:, FIELDS.index("c")] for nm in names}
        got["starts"] = np.asarray(C["starts"][:jc])
        G["WORLD"] = td / "kept"
        _CUBES.clear()
        return got
    try:
        _p.ARCHIVE, _p.DERIVED = td / "archive", td / "derived"
        cs._MARKET.clear()                                                    # whether a whole-market pack is there: looked at afresh in this archive
        candles._held, ingest.live_tail = asked, asked
        cs.log_fix = lambda *a, **k: None                                      # NO NOTE IS EVER WRITTEN: what moved is known by looking
        cs._rows_in = counted
        XT.frozen = lambda: False
        XT.now = lambda: XT.moment(when["t"])
        G["load_facts"] = lambda built=None: facts
        hold_was = G["_hold_facts"]; G["_hold_facts"] = lambda built, hold: G["load_facts"](built)        # the facts stood in memory: the hold is its read (the hold has its own rig)
        G["universe_names"] = lambda ds_: list(names)
        dq._load = lambda: {"matrix": {"size": "1D", "starts": np.array([life0]), "ends": np.array([end_]), "cube": None, "row": {}}, "by_t": by_t, "recs": list(by_t.values()), "built": "rig-reading", "mtime": "rig-reading"}
        for d in days[:3]:
            add(d, {nm: bars(nm, d) for nm in names})
        out["laid"] = both("laid")
        add(days[3], {nm: ([] if nm == "A" else bars(nm, days[3])) for nm in names})   # (a) THE TAKING OUT: the newest session answered with no candle for A, in full for the others
        when["t"] = XT.et(days[4], "20:00")
        out["out"] = both("out")
        add(days[3], {nm: bars(nm, days[3]) for nm in names} if market else {"A": bars("A", days[3])})   # ... THE RETURN, no note of it
        out["back"] = both("back")
        add(days[1], {nm: bars(nm, days[1], 51.0 if nm == "B" else 50.0) for nm in names} if market else {"B": bars("B", days[1], 51.0)})   # (b) A REVISION WHERE IT STANDS: B's second session, as many candles, other numbers
        out["rev"] = both("rev")
        out["still"] = both("still")                                          # (c) NOTHING MOVED
        cs.rig_aged(td / "derived")
        build_matrix(z, "rigset", log=lambda *_: None), keep_cube(z, log=lambda *_: None)
        out["quiet"] = _rig_looked(lambda: (build_matrix(z, "rigset", log=lambda *_: None).get("paired") is not None, keep_cube(z, log=lambda *_: None)), cube_json(z))
        add(days[4], {nm: bars(nm, days[4]) for nm in names})                 # (g) A SESSION THE FILES DO NOT HOLD YET: read from behind, then brought up
        when["t"] = XT.et(days[5], "20:00")
        out["behind"] = both("behind", brought=False)
        out["brought"] = both("brought")
        try:                                                                  # THE REFUSAL: a reading of a stretch ending at no candle's end
            candles.reading("A", z, life0, out["brought"]["b"] - 1, world_)
            out["refused"] = None
        except ValueError as ex:
            out["refused"] = str(ex)
        code = G["_cube_code"]()                                              # (e) A LAY A RESTART STOPPED: the builder changed, the lay stopped after two rows
        G["_cube_code"] = lambda: code + "|the rig's next builder"
        G["JSON_EVERY"] = -1.0
        cells_of, laid_n = G["_cells_of"], []

        def stops(*a, **k):
            if len(laid_n) == 2:
                raise KeyboardInterrupt("the rig's restart")
            laid_n.append(a[0])
            return cells_of(*a, **k)
        G["_cells_of"] = stops
        _CUBES.clear()
        try:
            keep_cube(z, log=lambda *_: None)
        except KeyboardInterrupt:
            pass
        out["stopped clock"] = restated()
        G["_cells_of"] = cells_of
        under = json_e = None
        if cube_json(z).with_suffix(".laying.json").exists():
            json_e = fileio.read_json(cube_json(z).with_suffix(".laying.json"))
            under = sorted(json_e["laid"])
        add(days[2], {nm: bars(nm, days[2], 52.0 if nm == laid_n[1] else 50.0) for nm in names} if market else {laid_n[1]: bars(laid_n[1], days[2], 52.0)})   # meanwhile: a finished row's session revised
        bring()
        n0 = len(reads)
        _CUBES.clear()
        res_e = keep_cube(z, log=lambda *_: None)
        C = cube(z)
        jc = int(np.searchsorted(C["ends"], C["reach"], side="right"))
        reads_e = reads[n0:]
        out["restarted clock"] = restated()
        G["WORLD"] = td / "fresh-restart"
        _CUBES.clear()
        keep_cube(z, log=lambda *_: None)
        F = cube(z)
        out["restart"] = {"stopped": laid_n, "under": under, "res": res_e, "reads": reads_e, "file": C["file"] == (json_e or {}).get("file"),
                          "agree": all(np.array_equal(np.array(C["cube"][C["row"][nm], :jc, :]), np.array(F["cube"][F["row"][nm], :jc, :]), equal_nan=True) for nm in names) and F["reach"] == C["reach"]}
        G["WORLD"] = td / "kept"
    except Exception as ex:
        import traceback
        out["error"] = "%s: %s %s" % (type(ex).__name__, ex, traceback.format_exc()[-3000:])
    finally:
        (_p.ARCHIVE, _p.DERIVED, dq._load, XT.now, XT.frozen, candles._held, ingest.live_tail, cs.log_fix, cs._rows_in, G["load_facts"], G["universe_names"], G["WORLD"],
         G["_cube_code"], G["_cells_of"], G["JSON_EVERY"]) = real
        G["_hold_facts"] = hold_was
        cs._MARKET.clear()
        _CUBES.clear()
    if "error" in out:
        chk("A ROW NAMES WHAT IT READ (%s): the rig ran" % kind, False, out["error"])
        return
    ck = {k_: out[k_]["clock"] for k_ in ("laid", "out", "back", "rev", "still", "behind", "brought")}
    moved_ = lambda k_: ck[k_][1][0] > ck[k_][0][0] and not ck[k_][1][1]
    chk("A LAID CELL RESTATED IS SAID, A CELL ADDED IS NOT (%s; world.restated): the first lay, a session added (one name taken empty), nothing moved, a session read from behind and brought up leave the clock; a laid cell filled in and a revision move it, ended (the matrix and the cube each say theirs); a lay stopped after it began leaves it under way, and the writer's next laying ends it" % kind,
        not any(moved_(k_) or ck[k_][1] != ck[k_][0] for k_ in ("laid", "out", "still", "behind", "brought")) and moved_("back") and moved_("rev")
        and out["stopped clock"][1] and not out["restarted clock"][1] and out["restarted clock"][0] > out["stopped clock"][0], (ck, out["stopped clock"], out["restarted clock"]))
    st = out["brought"]["starts"]
    at_day = lambda k: int(np.searchsorted(st, XT.parts_ns(cal, days[k])[0]))
    d1, d2, d3, d4 = at_day(1), at_day(2), at_day(3), at_day(4)
    held = lambda o, nm, a, b: int(np.isfinite(o["c"][nm][a:b]).sum())
    names_read = lambda o: sorted({s for s, sz, n in o["reads"] if n})
    rows_read = lambda o: sum(n for _s, _z, n in o["reads"])
    chk("(a) THE RETURN WITH NO NOTE (%s): A's newest session taken in empty is laid empty, and when it returns in full with nothing logged A's row holds it again - "
        "read from that session's slot on, no other name's file read; the matrix, the universes' cube and a cube laid fresh agree after each step" % kind,
        out["laid"]["agree"] and out["out"]["agree"] and out["back"]["agree"] and held(out["out"], "A", d3, d4) == 0 and held(out["out"], "B", d3, d4) > 0
        and held(out["back"], "A", d3, d4) == held(out["back"], "B", d3, d4) > 0 and names_read(out["back"]) == ["A"] and out["back"]["cube"]["moved"] == 1,
        {k: (out[k]["agree"], out[k]["cube"], out[k]["mx"], names_read(out[k])) for k in ("laid", "out", "back")})
    chk("(b) A REVISION WHERE IT STANDS (%s): B's second session put again with as many candles, nothing logged - its slots hold the new numbers, the cells before it byte-equal, "
        "and only B's file read, from that session on" % kind,
        out["rev"]["agree"] and np.array_equal(out["rev"]["c"]["B"][:d1], out["back"]["c"]["B"][:d1], equal_nan=True) and not np.array_equal(out["rev"]["c"]["B"][d1:d2], out["back"]["c"]["B"][d1:d2], equal_nan=True)
        and names_read(out["rev"]) == ["B"] and out["rev"]["cube"]["moved"] == 1 and out["rev"]["mx"].get("moved") == 1,
        (out["rev"]["cube"], out["rev"]["mx"], names_read(out["rev"])))
    chk("(c) NOTHING MOVED (%s): a pass of both keepers reads no row of any file (the store's tables answer), and agrees" % kind,
        out["still"]["agree"] and rows_read(out["still"]) == 0 and out["still"]["mx"].get("paired") is not None, (out["still"]["mx"], out["still"]["cube"], out["still"]["reads"][:6]))
    (paired_q, done_q), looked_q = out["quiet"]
    chk("...AND COSTS NOTHING (%s): once the files have stood a moment, the next pass of both keepers asks no name's reading and no name's reach again, opens no file of the store and leaves the cube's json as it was" % kind,
        paired_q and looked_q == _RIG_QUIET and not any(done_q[k_] for k_ in ("laid", "again", "moved", "continued", "lacking")), out["quiet"])
    behind_ok = (held(out["behind"], "A", d4, len(st)) == 0 and out["behind"]["b"] < out["brought"]["b"] and names_read(out["brought"]) == list(names)) if market         else (held(out["behind"], "A", d4, len(st)) > 0 and out["behind"]["b"] == out["brought"]["b"] and rows_read(out["brought"]) == 0)
    chk("(g) FROM BEHIND, THEN BROUGHT UP (%s): a session the pack holds and the files not yet is laid from what the store makes of it in memory (the market's files have "
        "nothing behind them: the session comes with refresh_market, and is then read once, as new), and the bring-up that writes it makes no row of either keeper read again" % kind,
        out["behind"]["agree"] and behind_ok and out["brought"]["agree"]
        and out["brought"]["cube"]["moved"] == 0 and not out["brought"]["mx"].get("moved"), (out["behind"]["cube"], out["brought"]["cube"], out["brought"]["mx"], out["brought"]["reads"][:6]))
    seam_bad = []
    steps = ("laid", "out", "back", "rev", "still", "behind", "brought")
    for k in steps:
        for nm in names:
            (ka, fa, ia), (kb, fb, ib) = out[k]["asked"][nm], out[k]["answered"][nm]
            if ka != kb or not np.array_equal(fa, fb) or not np.array_equal(ia, ib):
                seam_bad.append((k, nm))
        if out[k]["asked_rows"]:
            seam_bad.append((k, "a reading asked read rows", out[k]["asked_rows"]))

    def moved_days(k_was, k_now, nm):
        (k0, fw, iw), (_k, fn, in_) = out[k_was]["asked"][nm], out[k_now]["asked"][nm]
        n_ = min(len(iw), len(in_))
        return [XT.label_at(cal, int(fn[i])) for i in np.flatnonzero(iw[:n_] != in_[:n_])]
    one_day = (moved_days("out", "back", "A") == [days[3]] and moved_days("out", "back", "B") == [] and moved_days("back", "rev", "B") == [days[1]]
               and moved_days("back", "rev", "A") == moved_days("back", "rev", "C") == [] and moved_days("rev", "still", "B") == [])
    chk("THE ACCESSOR'S SEAM (%s): after every step the reading asked without reading a row equals the one answered with the rows, day for day; a session's change moves "
        "that day's identity and no other day's, no other name's" % kind, seam_bad == [] and one_day,
        (seam_bad, moved_days("out", "back", "A"), moved_days("back", "rev", "B")))
    chk("A READING IS EXACT OR REFUSED (%s): a stretch ending at no candle's end is refused, naming the stretch" % kind,
        out["refused"] is not None and "no candle's end" in out["refused"], out["refused"])
    R = out["restart"]
    gone = sorted(set(names) - set(R["stopped"]))
    chk("(e) A LAY A RESTART STOPPED (%s): the rows it finished stand; a finished row whose session changed meanwhile is read again from that session, the row it never laid laid whole, "
        "the other finished row not read; the cube equals one laid fresh" % kind,
        R["under"] == sorted(R["stopped"]) and R["file"] and R["agree"] and sorted({s for s, _z, n in R["reads"] if n}) == sorted([R["stopped"][1]] + gone)
        and R["res"]["moved"] == 1 and R["res"]["laid"] == len(gone), (R["stopped"], R["under"], R["res"], sorted({s for s, _z, n in R["reads"] if n}), R["file"], R["agree"]))


_RIG_QUIET = {"readings": [], "reaches": [], "opened": [], "read": [], "json": False}   # what a pass that found nothing moved did (_rig_looked)


def _rig_looked(run, json_p):
    """(run()'s answer, what it cost: the names whose reading was asked, the names whose reach was, the store's files opened, the names whose
    candles were read, whether the cube's json was written)."""
    import candles
    did = {k: [] for k in ("readings", "reaches", "opened", "read")}
    real = candles._reading, candles.seen_of, fileio.open_read, candles.read_reading

    def noted(what, fn, said):
        def call(*a, **k):
            w = said(a)
            if w is not None:
                did[what].append(w)
            return fn(*a, **k)
        return call
    was = json_p.stat().st_mtime_ns
    candles._reading, candles.read_reading = noted("readings", real[0], lambda a: a[0]), noted("read", real[3], lambda a: a[0])
    candles.seen_of = noted("reaches", real[1], lambda a: a[0][0].sid)
    fileio.open_read = noted("opened", real[2], lambda a: Path(a[0]).name if Path(a[0]).name.startswith("s~") and Path(a[0]).suffix == ".bin" else None)
    try:
        got = run()
    finally:
        candles._reading, candles.seen_of, fileio.open_read, candles.read_reading = real
    return got, dict({k: sorted(set(v)) for k, v in did.items()}, json=json_p.stat().st_mtime_ns != was)


def _look_selftest(chk):
    """A PASS COSTS WHAT MOVED (_rig_fed): a universes' cube of three names kept again after each way a laid row can fall behind - a past session corrected in
    the file, in the pack alone, an ask that only confirmed, a split, a ticker's stretch, the row's own reading torn, a name that joins. At each: the
    names whose candles are read are those that moved, the cube is what one laid fresh holds, the next pass asks the store again of a row just laid whole and of
    no other, and the one after costs nothing."""
    import candle_store as cs
    G, out = globals(), {}
    with _rig_fed(("A", "B", "C", "D"), ("A", "B", "C")) as R:
        kept, secs = G["WORLD"], {f["t"]: f for f in R.facts["securities"]}

        def brought():
            for nm in R.every:
                for z_ in (R.src, R.z):
                    cs.refresh(z_, nm)
            cs.rig_aged(kept.parent / "derived")

        def passed():
            _CUBES.clear()
            return _rig_looked(lambda: keep_cube(R.z, log=lambda *_: None), cube_json(R.z))

        def cells():
            _CUBES.clear()
            C = cube(R.z)
            jc = int(np.searchsorted(C["ends"], C["reach"], side="right"))
            return {nm: (np.array(C["cube"][C["row"][nm], :jc]).tobytes(), np.array(C["digests"][C["row"][nm], :jc]).tobytes()) for nm in C["laid"]}

        def step(name, want, move, bring=True):
            move()
            if bring:
                brought()
            (did, cost), settled, after = passed(), passed(), passed()
            mine = cells()
            G["WORLD"] = kept.parent / ("fresh-%d" % len(out))
            _CUBES.clear()
            keep_cube(R.z, log=lambda *_: None)
            fresh = cells()
            G["WORLD"] = kept
            counts = {k: did[k] for k in ("laid", "again", "moved", "continued", "lacking") if did[k]}
            still = lambda p: not any(p[0][k] for k in ("laid", "again", "moved", "continued", "lacking"))
            out[name] = (cost["read"], counts) == want and mine == fresh and len(mine) == len(R.laid) and after[1] == _RIG_QUIET and still(after) \
                and dict(settled[1], readings=[], opened=[]) == _RIG_QUIET and set(settled[1]["readings"]) <= set(want[0]) and still(settled), (cost, counts, mine == fresh, settled, after)

        def corrected(nm, d, by):
            R.off[(nm, d)] = by
            R.when["t"] += 600 * XT.NS
            R.pack(nm, d)

        def torn():
            d = fileio.read_json(cube_json(R.z))
            rm = _Reading(cube_json(R.z).parent / d["file"], d["shape"][0])
            rm.mm[d["names"].index("A"), 1] = 0
            rm.close()

        def began_later():
            secs["C"]["stretches"][0][1] = int(XT.parts_ns(R.cal, R.days[1])[0])
            R.faced()

        def split():
            secs["B"]["split_moments"] = [[int(XT.parts_ns(R.cal, R.days[2])[0]), 0.5]]
            R.faced()
        brought()
        _CUBES.clear()
        keep_cube(R.z, log=lambda *_: None)
        step("nothing", ([], {}), lambda: None)
        step("a past session corrected", (["B"], {"moved": 1}), lambda: corrected("B", R.days[1], 3.0))
        step("a past session corrected in the pack, its files not brought up", (["C"], {"moved": 1}), lambda: corrected("C", R.days[0], 2.0), bring=False)
        step("... then brought up", ([], {}), lambda: None)
        step("an ask that confirmed what was held", ([], {}), lambda: corrected("A", R.days[1], 0.0))
        step("a split", (["B"], {"again": 1}), split)
        step("a ticker's stretch", (["C"], {"again": 1}), began_later)
        step("a row's own reading torn", (["A"], {"moved": 1}), torn, bring=False)   # no file of the store touched: only the row itself says it
        step("a name that joins", (["D"], {"laid": 1}), lambda: R.laid.append("D"))
    for name, (ok, seen) in out.items():
        chk("A PASS COSTS WHAT MOVED - %s: the names read are those that moved, the cube is one laid fresh, the next pass looks again at no row but those and writes no json, and the one after asks no reading and no reach and opens no file" % name, ok, seen)
    chk("...every way a row falls behind was met", len(out) == 9, list(out))


def _identity_selftest(chk):
    """THE SAME READ, ITS IDENTITY WITHOUT ITS CELLS (identity), through the real archive, store and accessor in a scratch folder: at every
    step its ids are those of world.matrix's own cells, and the names whose candles were read to say so are exactly those whose candles moved."""
    for market in (False, True):
        _rig_identity(chk, market)


def _rig_identity(chk, market):
    import json as _json
    import scratch
    import candles
    import candle_store as cs
    import candles_archive as arc
    import dataset_query as dq
    import ingest
    import paths as _p
    cal, G, ms = XT.Calendar.xnys(), globals(), 1_000_000
    z = XT.size_named(1, "day") if market else XT.size_named(1, "hour")
    src = z if market else candles.FINEST
    kind = "the whole market's replies at %s" % z if market else "each name's minutes, asked at %s" % z
    days = [d for d in cal.dates if d >= "2024-03-04"][:7]
    P = [[int(x) for x in XT.parts_ns(cal, d)] for d in days]
    names, when = ["A", "B", "C"], {"t": XT.et(days[3], "02:30")}

    def bars(nm, d, base=50.0, hhmm=("09:30", "10:45", "12:15", "15:59")):
        if market:
            return [{"T": nm, "t": P[days.index(d)][2] // ms, "o": base, "h": base * 1.01, "l": base * 0.99, "c": base + 0.1, "v": 1000.0, "vw": base, "n": 10}]
        return [{"t": XT.et(d, hm) // ms, "o": base, "h": base * 1.01, "l": base * 0.99, "c": base + i / 10, "v": 1000.0 + i, "vw": base, "n": 10} for i, hm in enumerate(hhmm)]

    def add(d, by_name, at=None):                                            # one session's frames -> whether each said anything new
        at = XT.et(cal.dates[cal.index(d) + 1], "02:00") // XT.NS if at is None else at // XT.NS
        frames = [("@market", [c for nm in names for c in by_name.get(nm, [])])] if market else list(by_name.items())
        return [arc.add({"size": cs.archive_size(src), "scope": scope, "url": "rig", "asked": {"from": d, "to": d}, "asked_at": at, "got_at": at,
                         "pages": [_json.dumps({"results": c}).encode()]}) for scope, c in frames]

    def bring():
        if market:
            cs.refresh_market(z)
        else:
            for nm in names:
                cs.refresh(src, nm)
                cs.refresh(z, nm)

    def world_of(splits=()):
        fs = {"span": [P[0][0], P[-1][3]], "securities": [{"t": nm, "holder": True, "stretches": [[nm, P[0][0], P[-1][3]]], "split_moments": [list(x) for x in splits] if nm == "A" else [], "life": [P[0][0], None]} for nm in names]}
        by_t = dq.identity_of(cube_inputs(fs))["by_t"]
        return {"matrix": {"size": "the rig's", "starts": np.array([p[0] for p in P[:3]]), "ends": np.array([p[3] for p in P[:3]]), "cube": None, "row": {}}, "by_t": by_t, "recs": list(by_t.values()), "built": "rig", "mtime": "rig"}
    member = np.array([[1, 1, 1], [1, 1, 0], [0, 0, 1]], dtype=bool)         # B leaves the set and C joins it on the last day laid
    td = Path(scratch.folder(prefix="orchard-identity-"))
    real = (_p.ARCHIVE, _p.DERIVED, dq._load, XT.now, XT.frozen, candles._held, ingest.live_tail, candles.known_by, candles.rows, G["members_of"])
    read, ds = [], [world_of()]
    known_real, rows_real = candles.known_by, candles.rows

    def rows(sid, *a, **k):
        read.append(sid)
        return rows_real(sid, *a, **k)

    fed = []

    def feed_asked(size_, scope, *a, **k):                                    # the feed's stand-in answers nothing and is noted: raised in one of live_ahead's threads, the others would outlive the rig and meet the real one
        fed.append(scope)
    said = {}

    def look(b, size=z, kind_="full", ids=names, a=None):
        """(the names read for the identity, whether its ids are the matrix's own, the ids)"""
        del read[:]
        a = P[0][0] if a is None else a
        I = identity(ds[0], kind_, 0.0, size, a, b, EVERY_PART, ids=ids)
        got = sorted(read)
        _KEPT.clear()
        M = matrix(ds[0], kind_, 0.0, size, a, b, EVERY_PART, ids=ids)
        ok = I.ids == M.ids and np.array_equal(read_ids(I, I.m), read_ids(M, M.m)) and set_id(I) == set_id(M) and I.m == M.m and M.m > 0
        return got, bool(ok), read_ids(I, I.m).tobytes()

    def step(name, want, *a, **k):
        said[name] = look(*a, **k) + (want,)
        return said[name][2]
    laid, past = P[2][3], P[3][3]
    try:
        _p.ARCHIVE, _p.DERIVED = td / "archive", td / "derived"
        for m_ in (cs._MARKET, _KEPT, _READ_AS, _CUBES):
            m_.clear()
        candles._held, ingest.live_tail, candles.rows = (lambda *a, **k: None), feed_asked, rows
        candles.known_by = lambda t: (int(t), None)
        XT.frozen, XT.now = (lambda: False), (lambda: XT.moment(when["t"]))
        dq._load = lambda: ds[0]
        G["members_of"] = lambda ds_, kind_, floor_: member
        for d in days[:3]:
            add(d, {nm: bars(nm, d) for nm in names})
        bring()
        i0 = step("the first look", names, laid)
        n1 = len(_READ_AS)
        step("nothing moved", [], laid)
        step("nothing moved, again", [], laid)
        chk("NOTHING IT READ MOVED: the second and third looks read no candle, and hold no more than the first left (%s)" % kind, n1 == len(_READ_AS) == 3, (n1, len(_READ_AS)))
        step("a set, one name joining and one leaving", [], laid, kind_="sp500", ids=None)
        step("an end inside a candle", sorted(names * 2), XT.et(days[2], "11:00"))
        step("an end inside a candle, again", [], XT.et(days[2], "11:00"))
        v0 = {nm: candles.version(nm, z, P[0][0], laid, ds[0]) for nm in names}
        ask0 = int(cs.asked(src, "A")[cal.index(days[2])])
        when["t"] = XT.et(days[3], "09:00")
        new = add(days[2], {nm: bars(nm, days[2]) for nm in names}, XT.et(days[3], "08:00"))
        if market:
            cs.refresh_market(z)
        ask1 = int(cs.asked(src, "A")[cal.index(days[2])])
        chk("A CONFIRMATION, WHICH CHANGES NOTHING A READER SEES, MOVES NO WORD, while the moment the session was asked goes on (%s)" % kind,
            not any(new) and ask1 > ask0 and v0 == {nm: candles.version(nm, z, P[0][0], laid, ds[0]) for nm in names}, (new, ask0, ask1))
        step("a confirmation", [], laid)
        add(days[1], {nm: bars(nm, days[1], 51.0 if nm == "B" else 50.0) for nm in names} if market else {"B": bars("B", days[1], 51.0)})
        step("a correction in the pack, the files not yet", [] if market else ["B"], laid)   # a name's own pack is read from the moment it says it; the market's, as the refresh took it in
        bring()
        i1 = step("a correction brought up", ["B"] if market else [], laid)
        when["t"] = XT.et(days[4], "02:30")
        look(past)                                                            # the stretch looked at while the pack lacks its session: what the next step's word must move from
        add(days[3], {nm: bars(nm, days[3]) for nm in names})
        if not market:                                                        # the market's files have nothing behind them: its session comes with the bring-up
            step("a session the pack holds and the files not yet", names, past)
        bring()
        step("...brought up", [] if not market else names, past)
        step("a session added past the stretch", [], laid)
        ds[0] = world_of([(P[2][0], 0.5)])
        i2 = step("a split of one name's", ["A"], laid)
        ds[0] = world_of()
        chk("WHAT MOVED MOVED THE IDENTITY (%s)" % kind, i0 != i1 and i1 != i2, (i0 == i1, i1 == i2))
        # a file put in its place: the same length, the same time, the same generation, other cells
        path = cs.path_of(src, "B")
        h, rows_ = cs.read_rows(path, 0, P[-1][3])
        rows_ = np.array(rows_)
        cs._new_file(path, h, rows_, cs.held_sessions(rows_))
        look(laid, size=src)
        st0 = os.stat(path)
        rows_[0, 5] += 10_000
        cs._new_file(path, h, rows_, cs.held_sessions(rows_))
        os.utime(path, ns=(st0.st_atime_ns, st0.st_mtime_ns))
        st1 = os.stat(path)
        chk("...the scene: a file of the same length, time and generation, one close moved (%s)" % kind, (st0.st_size, st0.st_mtime_ns) == (st1.st_size, st1.st_mtime_ns))
        step("a file put in its place, equal in length, time and generation", ["B"], laid, size=src)
        chk("ONE WORD FOR A FILE AS WRITTEN: what a version says of a file is what its header is kept by (candle_store._file_version) (%s)" % kind,
            cs._HEADS.get(str(path))[0] == dict(w for w in cs.version(src, "B", P[0][0], laid)[0] if isinstance(w, tuple) and w[0] == src)[src], (cs._HEADS.get(str(path))[0], cs.version(src, "B", P[0][0], laid)))
        # a write left part done: nothing read through it is kept
        with open(path, "r+b") as fh:
            g = cs._generation(fh)[0]
            fh.seek(cs._GEN_AT)
            fh.write(cs._GENERATION.pack(g + 1, 0.0))
        if not market:                                                        # the market's file left so is refused in words (candle_store.read)
            step("a file left part written", ["B"], laid, size=src)
            step("a file left part written, again: not kept", ["B"], laid, size=src)
        with open(path, "r+b") as fh:
            fh.seek(cs._GEN_AT)
            fh.write(cs._GENERATION.pack(g + 2, 0.0))
        rows_[0, 5] -= 10_000
        cs._new_file(path, h, rows_, cs.held_sessions(rows_))
        look(laid)

        def during(sid, *a, **k):                                             # a write landing between the look before the read and the look after it
            got = rows(sid, *a, **k)
            if sid == "B" and not landed:
                landed.append(1)
                bring()
            return got
        landed = []
        add(days[1], {nm: bars(nm, days[1], 53.0 if nm == "B" else 50.0) for nm in names} if market else {"B": bars("B", days[1], 53.0)})
        _READ_AS.clear()
        candles.rows = during
        identity(ds[0], "full", 0.0, z, P[0][0], laid, EVERY_PART, ids=names)
        candles.rows = rows
        step("a file written while it was read: not kept", ["B", "C"] if market else ["B"], laid)   # the market's one write is every file's: C's was looked at before it and read after, A's read before it holds what it held
        # the session under way
        now = XT.et(days[4], "11:05")
        when["t"] = now
        feed = lambda base: [c for c in bars("A", days[4], base, ("09:30", "09:50"))]

        def under(base, at):
            if market:
                got = [bars(nm, days[4], base if nm == "A" else 50.0)[0] for nm in names]
                r_ = np.concatenate([cs.encode([c], z) for c in got])
                cs.put_reply(z, days[4], P[4][0], at, names, r_)
            else:
                for nm in names:
                    if nm == "A" or base == 60.0:
                        cs.tail(src, nm, days[4], P[4][0], cs.encode(feed(base), src), at - arc.FEED_DELAY, at)
        b_u = now - arc.FEED_DELAY
        under(60.0, now)
        u0 = look(b_u)[2]
        step("the session under way, nothing new", [], b_u)
        under(61.0, now + 1)
        when["t"] = now + 1
        if market:                                                            # a moment that is a reply's reach reads that reply however many land after it (candle_store.reply): the next is read at its own
            chk("A MOMENT THAT IS A REPLY'S REACH READS WHAT IT READ, a newer reply landed (%s)" % kind, step("the session under way as of the reply before", [], b_u) == u0)
            b_u += 1
        said["the feed's next answer"] = look(b_u) + (None,)
        moved_ = set(said["the feed's next answer"][0])
        chk("...and moves the identity (%s)" % kind, said["the feed's next answer"][2] != u0)
        step("the feed's next answer, again", [], b_u)
        step("the laid stretch beside it", [], laid)
        if not market:                                                        # a tail grown old: the feed is asked for it by the look that reads no candle
            when["t"], b_o = now + 2 * candles.FEED_LEN, b_u + 2 * candles.FEED_LEN
            look(b_o)                                                         # read once to the moment the feed's reach has come to
            del fed[:]
            step("a tail grown old", [], b_o)
            chk("AN ANSWER KEPT LEAVES THE FEED NO LESS ASKED: a look that reads no candle asks for every name's tail grown old (%s)" % kind, set(fed) == set(names), fed)
            del fed[:]
            look(b_u)
            chk("...and a look ending where those tails reach asks for none, however old they are (%s)" % kind, fed == [], fed)
            when["t"] = now + 1
        chk("THE FEED'S NEXT ANSWER MOVES WHO IT ANSWERS FOR, ONCE, AND NO SETTLED STRETCH (%s): %s" % (kind, sorted(moved_)), (moved_ <= {"A"}) if not market else moved_ <= set(names), said["the feed's next answer"][0])
        try:
            identity(ds[0], "full", 0.0, z, P[0][0], laid, EVERY_PART, ids=names).vals("c", 0, 1)
            refused = ""
        except ValueError as ex:
            refused = str(ex)
        chk("AN IDENTITY HOLDS NO CELLS: a value asked of it is refused (%s)" % kind, "holds no cells" in refused, refused)
        if market:
            candles.known_by = known_real
            when["t"] = XT.et(days[4], "19:00")                             # the session's close asked soon after it, then once more: how far it is seen goes on
            add(days[4], {nm: bars(nm, days[4]) for nm in names}, XT.et(days[4], "16:40"))
            bring()
            r0, w0 = candles.known_by(when["t"])[0], candles.version("A", z, P[0][0], P[4][3], ds[0])
            add(days[4], {nm: bars(nm, days[4]) for nm in names}, XT.et(days[4], "17:40"))
            bring()
            r1, w1 = candles.known_by(when["t"])[0], candles.version("A", z, P[0][0], P[4][3], ds[0])
            chk("A CONFIRMATION THAT SEES A SESSION FURTHER MOVES THE MOMENT THE DATA REACHES, which a run is cut at and its key holds, and no word of the read (%s)" % kind, r1 > r0 and w0 == w1, (r0, r1, w0 == w1))
    finally:
        (_p.ARCHIVE, _p.DERIVED, dq._load, XT.now, XT.frozen, candles._held, ingest.live_tail, candles.known_by, candles.rows, G["members_of"]) = real
        for m_ in (cs._MARKET, _KEPT, _READ_AS, _CUBES):
            m_.clear()
    unlike = [k for k, v in said.items() if not v[1]]
    chk("THE IDENTITY IS THE MATRIX'S OWN at every step (%s, %d steps): %s" % (kind, len(said), ", ".join(said)), not unlike, unlike)
    wrong = {k: (v[0], v[3]) for k, v in said.items() if v[3] is not None and v[0] != v[3]}
    chk("...AND THE NAMES READ TO SAY IT ARE THOSE WHOSE CANDLES MOVED, each once (%s)" % kind, not wrong, wrong)


@contextlib.contextmanager
def _rig_fed(every, laid):
    """A SCENE WITH A FEED, through the real archive, store, accessor, lay and engine in a scratch folder (`with _rig_fed(every, laid) as R:`): the
    names `every`, their minutes of three trading days in the archive, a world of those days, a universes' cube of the names `laid` (R.lay: laid as
    far as the records reach), and the feed a stand-in that notes who is asked. R.at(day, hh:mm) sets the clock; R.asked(read) makes a read with
    nothing kept from the read before and every answer of the feed's grown old, so whatever is asked, is asked -> (who, the answer); R.pack(name,
    day) is the archive's ask of a day now, answered otherwise by what R.off says ({(name, day): what its prices moved by}); R.facts are the facts
    the lay reads, R.faced() the world brought to them."""
    import json as _json
    import types
    import scratch
    import candles
    import candle_store as cs
    import candles_archive as arc
    import dataset_query as dq
    import ingest
    import paths as _p
    cal, G, ms = XT.Calendar.xnys(), globals(), 1_000_000
    src = candles.FINEST
    R = types.SimpleNamespace(cal=cal, z=XT.size_named(1, "hour"), src=src, every=list(every), laid=list(laid), when={"t": 0}, fed=[], asz=cs.archive_size(src))
    R.days = [d for d in cal.dates if d >= "2024-03-04"][:4]
    R.today, R.next = R.days[-1], cal.dates[cal.index(R.days[-1]) + 1]
    sl = XT.stretches(cal, [(d, d) for d in R.days[:-1]])
    R.st, R.en = np.array([s_ for s_, _e in sl], dtype=np.int64), np.array([e_ for _s, e_ in sl], dtype=np.int64)
    facts = {"built": "rig-feed-asked", "span": [int(R.st[0]), int(R.en[-1])],
             "securities": [{"t": nm, "holder": True, "stretches": [[nm, int(R.st[0]), int(R.en[-1])]], "split_moments": [], "life": [int(R.st[0]), None]} for nm in R.every]}
    by_t = dq.identity_of(cube_inputs(facts))["by_t"]
    R.facts, R.off = facts, {}
    R.ds = {"matrix": {"size": candles.DATASET_SIZE, "starts": R.st, "ends": R.en, "cube": np.zeros((len(R.every), len(R.st), len(FIELDS))), "row": {nm: i for i, nm in enumerate(R.every)}},
            "by_t": by_t, "recs": list(by_t.values()), "dates": R.days[:-1], "built": facts["built"], "mtime": facts["built"]}

    def reply(nm, d):
        """The vendor's reply for a name's day asked now: its candles ended by now less the feed's delay."""
        at = [XT.et(d, "%02d:%02d" % (h, m)) for h in range(9, 20) for m in (30, 59)]
        base = 50.0 + R.every.index(nm) + R.off.get((nm, d), 0.0)
        bars = [{"t": t // ms, "o": base, "h": base + 1, "l": base - 1, "c": base + i / 100, "v": 100.0 + i, "vw": base, "n": 10} for i, t in enumerate(at) if t + candles.FEED_LEN <= R.when["t"] - arc.FEED_DELAY]
        return {"size": R.asz, "scope": nm, "url": "rig", "asked": {"from": d, "to": d}, "asked_at": R.when["t"] / XT.NS, "got_at": R.when["t"] / XT.NS, "pages": [_json.dumps({"results": bars}).encode()]}

    def feed(_size, scope):
        R.fed.append(scope)
        return reply(scope, cal.session_of(R.when["t"] - arc.FEED_DELAY)[0])

    def asked(read):
        R.when["t"] += 2 * candles.FEED_LEN
        _KEPT.clear()
        _READ_AS.clear()
        del R.fed[:]
        got = read()
        return sorted(R.fed), got

    def lay():
        keep_cube(R.z, log=lambda *_: None)
        _CUBES.clear()
        return laid_through(R.ds, R.z)
    def faced():
        R.ds["by_t"] = dq.identity_of(cube_inputs(facts))["by_t"]
        R.ds["recs"] = list(R.ds["by_t"].values())
    R.faced, R.asked, R.lay, R.pack = faced, asked, lay, (lambda nm, d: arc.add(reply(nm, d)))
    R.at = lambda d, hhmm: R.when.update(t=XT.et(d, hhmm))
    td = Path(scratch.folder(prefix="orchard-feed-asked-"))
    live_real = ingest.live_tail
    real = (_p.ARCHIVE, _p.DERIVED, _p.KEPT, dq._load, XT.now, XT.frozen, candles._held, ingest.live_tail, candles.known_by, G["load_facts"], G["universe_names"], G["_hold_facts"], G["WORLD"])
    try:
        _p.ARCHIVE, _p.DERIVED, _p.KEPT, G["WORLD"] = td / "archive", td / "derived", td / "kept", td / "world"
        for m_ in (cs._MARKET, _KEPT, _READ_AS, _CUBES):
            m_.clear()
        candles._held, candles.known_by = (lambda *a, **k: None), (lambda t: (int(t), None))
        ingest.live_tail = lambda size, scope, cal_=None, fetch=None: live_real(size, scope, cal_, feed)
        XT.frozen, XT.now = (lambda: False), (lambda: XT.moment(R.when["t"]))
        dq._load, G["load_facts"], G["universe_names"], G["_hold_facts"] = (lambda: R.ds), (lambda built=None: facts), (lambda ds_: list(R.laid)), (lambda built, hold: facts)
        R.at(R.today, "02:00")
        for nm in R.every:
            for d in R.days[:-1]:
                R.pack(nm, d)
        yield R
    finally:
        (_p.ARCHIVE, _p.DERIVED, _p.KEPT, dq._load, XT.now, XT.frozen, candles._held, ingest.live_tail, candles.known_by, G["load_facts"], G["universe_names"], G["_hold_facts"], G["WORLD"]) = real
        for m_ in (cs._MARKET, _KEPT, _READ_AS, _CUBES):
            m_.clear()


def _feed_asked_selftest(chk):
    """THE FEED IS ASKED FOR WHAT THE WORLD DOES NOT HOLD (_rig_fed): a universes' cube laid into the trading day under way over three names, a fourth
    it does not hold, before the archive holds the day's session and after."""
    import candles
    import candle_store as cs
    import candles_archive as arc
    laid, every = ["A", "B", "C"], ["A", "B", "C", "X"]
    got, reach = {}, {}
    with _rig_fed(every, laid) as R:
        ds, z, cal, a0, en, asked = R.ds, R.z, R.cal, int(R.st[0]), R.en, R.asked

        def both(b, ids, flow=False):
            """The two reads of one stretch, each with who it asked, and whether the identity is the matrix's own."""
            who_i, I = asked(lambda: identity(ds, "full", 0.0, z, a0, b, EVERY_PART, ids=ids))
            who_m, M = asked(lambda: matrix(ds, "full", 0.0, z, a0, b, EVERY_PART, ids=ids, flow=flow))
            return who_i, who_m, flow or (I.m == M.m > 0 and np.array_equal(read_ids(I, I.m), read_ids(M, M.m)))
        for phase, at in (("before the archive holds the session", "12:05"), ("after it does", "18:35")):
            R.at(R.today, at)
            if phase == "after it does":
                for nm in laid:                                           # the fourth stays as its last reply left it
                    R.pack(nm, R.today)
            asked(lambda: matrix(ds, "full", 0.0, z, a0, R.when["t"], EVERY_PART, ids=laid))   # someone reads the three through now: each is seen as far as the feed goes
            L = reach[phase] = R.lay()
            for p_, _t in cs._tail_files(R.src, "A"):                     # A's replies lost: what the world holds of it no answer says any more
                p_.unlink()
            inside = XT.slot_at(cal, L - 1, z, EVERY_PART)[0] + (L - XT.slot_at(cal, L - 1, z, EVERY_PART)[0]) // 2   # a moment inside the last candle laid
            for name, b in (("to the reach", L), ("inside the last candle laid", inside), ("to the world's last candle", int(en[-1]))):
                got[phase, name, "held"], got[phase, name, "one more"] = both(b, laid), both(b, every)
                got[phase, name, "with its flow"] = both(b, laid, True)
                got[phase, name, "a name's own read"] = asked(lambda: candles.rows("A", z, a0, b, EVERY_PART)["c"].tolist())
                got[phase, name, "a name's own flow"] = asked(lambda: candles.rows("A", z, a0, b, EVERY_PART, flow=True)["c"].tolist())
            got[phase, "past"] = both(R.when["t"], every)
            got[phase, "past, one name"] = asked(lambda: len(candles.rows("A", z, a0, R.when["t"], EVERY_PART)["c"]))[0]
            got[phase, "in the pack"] = R.today in arc.held(R.asz, "A")
    phases = list(reach)
    chk("the scene: a cube laid into the trading day under way, before the archive holds its session and after",
        [got[p, "in the pack"] for p in phases] == [False, True] and int(en[-1]) < reach[phases[0]] < reach[phases[1]], {p: XT.wall(r) for p, r in reach.items()})
    for p in phases:
        ends = [k[1] for k in got if k[0] == p and k[-1] == "held"]
        asks = {e: [got[p, e, w][:2] for w in ("held", "with its flow")] + [got[p, e, w][0] for w in ("a name's own read", "a name's own flow")] for e in ends}
        chk("A STRETCH INSIDE WHAT THE WORLD HOLDS ASKS THE FEED NOTHING, %s: the identity, the matrix, the matrix with its flow, a name's own read and its flow - of a name whose replies are lost too (%s)" % (p, ", ".join(ends)),
            all(a == [([], []), ([], []), [], []] for a in asks.values()), asks)
        more = {e: got[p, e, "one more"][:2] for e in ends}
        chk("...ONE NAME MORE, WHICH THE CUBE DOES NOT HOLD, IS THE ONE NAME ASKED, %s - once: its answer has seen the stretch, so the next read of it and one ending sooner ask nothing" % p,
            more == {"to the reach": (["X"], []), "inside the last candle laid": ([], []), "to the world's last candle": ([], [])}, more)
        chk("...A STRETCH REACHING PAST IT ASKS FOR EVERY NAME, %s, and a name's own read for that name" % p,
            got[p, "past"][:2] == (every, every) and got[p, "past, one name"] == ["A"], (got[p, "past"], got[p, "past, one name"]))
        chk("...the identity the matrix's own at each, %s" % p, all(v[2] for k, v in got.items() if k[0] == p and k[-1] in ("held", "one more", "past")), [k for k, v in got.items() if k[0] == p and k[-1] in ("held", "one more", "past") and not v[2]])


def _feed_unseen_selftest(chk):
    """A NAME'S FEED IS ASKED ONLY FOR MOMENTS THE READ TAKES THAT NO ANSWER HAS SEEN (_rig_fed), by every reader: a look at one name, a map and the lines
    over a set, a run of the engine made and continued twice, the finest candles, a first candle, the lay - in the session, after the archive was asked for the closed session with the
    feed's reach still in its trading day, before the next session and with every part of the day shown."""
    import candles
    import kept as KP
    import rule_strategy as RS
    import timeline as TL
    names = ["A", "B", "C"]
    line = lambda what, n: {"while": [{"src": "close~s/%s" % XT.size_named(1, "hour"), "what": what, "obj": {"num": n}}], "exec": "next_open"}
    rule = {"buy": [line("above", 1)], "sell": [line("below", 1)]}
    got, fell = {}, []
    with _rig_fed(names, names) as R:
        ds, z, a0, asked, fine = R.ds, R.z, int(R.st[0]), R.asked, XT.size_named(15, "minute")   # a size the cube holds, and one no cube holds

        def over(size, b, parts):
            M = matrix(ds, "full", 0.0, size, a0, b, parts, ids=names)
            return M.m, read_ids(M, M.m).tobytes()

        def run(tag):
            """The run over the names, kept and continued as a book's (rule_strategy.kept_piece): what it is keyed by."""
            S_, end = TL.StoreSource(), candles.run_reach(z, candles.SESSION, R.when["t"])
            Rd = RS.Reads(rule, names, z)
            with KP.holding():
                t_ = KP.tally()
                for nm in names:
                    RS.kept_piece(("rig unseen", tag, nm), lambda nm=nm: RS.rule_runs(nm, rule, z, R.cal, drawn=False)[0], nm, Rd, S_, end)
                fell.append((t_["made"], t_["continued"]))
                return [Rd.of(nm, Rd.reach(), S_) for nm in names] + [Rd.whole(end)]

        def outright(nm):
            """The session's walk of today as the matcher reads it, its records largest first."""
            import matcher as M_
            k = R.cal.index(R.today)
            op, cl = R.cal.open(R.today), R.cal.close(R.today)
            return M_._Levels(TL.StoreSource().records(nm), k, R.today, op, cl).get(0) is not None

        def again():
            """One name's series read by two sources in one making: the second is the first's, kept (timeline._Series._adopt)."""
            with KP.holding():
                return [len(TL.Door(TL.Clock(R.when["t"]), TL.StoreSource(), R.cal).candles("A", z)) for _i in range(2)]
        import types
        from brokers import sim
        hour = 60 * candles.FEED_LEN
        for phase, d, at in (("session", R.today, "12:05"), ("evening", R.today, "18:35"), ("morning", R.next, "08:05")):
            R.at(d, at)
            if phase != "session":
                for nm in names:
                    R.pack(nm, R.today)
            g = got[phase] = {}
            g["a look at the session"] = asked(lambda: candles.rows("A", fine, a0, R.when["t"], candles.SESSION)["c"].tolist())
            g["a map of the session"] = asked(lambda: over(fine, R.when["t"], candles.SESSION))
            g["the lines"], g["the lines again"] = (asked(lambda: over(fine, R.when["t"], candles.SESSION)) for _i in range(2))
            g["the run made"], g["the run continued"], g["the run continued again"] = (asked(lambda: run(phase)) for _i in range(3))
            g["the matcher's session"] = asked(lambda: outright("A"))
            g["the finest"] = asked(lambda: len(candles.under("A", z, a0, R.when["t"])["c"]))
            g["the first candle"] = asked(lambda: candles.first_moment("A", z))
            g["the reach of an hour's reader"] = asked(lambda: TL.StoreSource().reached("A", R.when["t"], z))
            g["a series read again"] = asked(again)
            g["the candle so far"] = asked(lambda: TL.Door(TL.Clock(R.when["t"]), TL.StoreSource(), R.cal).so_far("A", XT.size_named(1, "day")))
            g["the sim broker's carry"] = asked(lambda: sim.Sim._target(types.SimpleNamespace(cal=R.cal), "A", R.today, TL.StoreSource()))
            g["a look at every part"] = asked(lambda: candles.rows("A", fine, a0, R.when["t"], EVERY_PART)["c"].tolist())
            g["a map of every part"] = asked(lambda: over(fine, R.when["t"], EVERY_PART))
            g["a look to an hour ago"] = asked(lambda: candles.rows("A", fine, a0, R.when["t"] - hour, EVERY_PART)["c"].tolist())
            g["a map to an hour ago"] = asked(lambda: over(fine, R.when["t"] - hour, EVERY_PART))
            g["a run cut an hour ago"] = asked(lambda: TL.Truncated(TL.StoreSource(), R.cal, R.when["t"] - hour).reached("A", R.when["t"], z))
            g["the lay"] = asked(R.lay)
    who = {p: {k: v[0] for k, v in g.items()} for p, g in got.items()}
    one, all_, now_ = ["A"], names, ("a look at every part", "a map of every part")
    singles = ("a look at the session", "the matcher's session", "the finest", "the first candle", "the reach of an hour's reader", "a series read again", "the candle so far", "the sim broker's carry")
    many = ("a map of the session", "the lines", "the lines again", "the run made", "the run continued", "the run continued again")
    past = ("a look to an hour ago", "a map to an hour ago", "a run cut an hour ago", "the lay")
    chk("IN THE SESSION EVERY READ TO NOW ASKS EACH OF ITS NAMES, ONCE EACH TIME ITS LAST ANSWER HAS GROWN OLD: a look one name, a map, the lines and a run over a set every name of it",
        all(who["session"][k] == one for k in singles) and all(who["session"][k] == all_ for k in many) and [who["session"][k] for k in now_] == [one, all_], who["session"])
    for p, words_ in (("evening", "AFTER THE ARCHIVE'S ASK OF THE CLOSED SESSION, THE FEED'S REACH STILL IN ITS TRADING DAY"), ("morning", "BEFORE THE NEXT SESSION, NOTHING OF ITS DAY ASKED YET")):
        chk("%s, A READ OF THE SESSION'S PRICES ASKS NOTHING: a look, a map, the matcher's session, the finest candles, a first candle, how far an hour's reader sees, a series read again, the candle so far, a sim broker's carry" % words_,
            all(who[p][k] == [] for k in singles + ("a map of the session",)), who[p])
        chk("...the lines of a set made twice ask nothing and say the same" + " (%s)" % p, who[p]["the lines"] == who[p]["the lines again"] == [] and got[p]["the lines"][1] == got[p]["the lines again"][1], who[p])
        chk("...a run over the names, made and continued twice, asks nothing, and what it is keyed by is the same at each" + " (%s)" % p,
            who[p]["the run made"] == who[p]["the run continued"] == who[p]["the run continued again"] == [] and got[p]["the run made"][1] == got[p]["the run continued"][1] == got[p]["the run continued again"][1], who[p])
        chk("...AND A READ THAT SHOWS EVERY PART OF THE DAY TO NOW STILL ASKS: a look its name, a map every name" + " (%s)" % p, [who[p][k] for k in now_] == [one, all_], who[p])
    chk("A READ WHOSE STRETCH ENDS BEFORE WHAT THE ANSWERS HAVE SEEN ASKS NOTHING, at any hour: a look, a map, a run cut there, the lay", all(who[p][k] == [] for p in who for k in past), {p: {k: who[p][k] for k in past} for p in who})
    chk("the run was made once at each hour and continued after, every name of it", fell == [(3, 0), (0, 3), (0, 3)] * 3, fell)


def _one_version_selftest(chk):
    """THE NEWEST CANDLE HAS ONE VERSION (2026-11-04): over real slots, a hand cube and a hand store that says other numbers: the store moved under the cube, as the vendor's rewrite moves it. A rig whose store equals its cube would prove nothing."""
    import candles
    import dataset_query as dq
    cal = XT.Calendar.xnys()
    hour = XT.size_named(1, "hour")
    a0, b0 = XT.stretch(cal, "2024-03-04", "2024-03-08")
    day_sl = XT.slots(cal, a0, b0, "1D", EVERY_PART)
    st, en = np.array([s_ for s_, _e in day_sl], dtype=np.int64), np.array([e_ for _s, e_ in day_sl], dtype=np.int64)
    n_day, m_held = len(st), 3
    vc = FIELDS.index("c")
    cells = np.full((3, m_held, len(FIELDS)), np.nan)
    for r_, base_ in ((0, 100.0), (1, 200.0)):
        cells[r_, :, :] = base_ + np.arange(m_held)[:, None]
    cells[1, 1, :] = np.nan                                                    # B traded nothing on the second day
    mx = {"size": "1D", "cube": cells, "row": {"A": 0, "B": 1, "UNLAID": 2}, "starts": st[:m_held], "ends": en[:m_held]}
    ds = {"matrix": mx, "mtime": ("one version", 1), "recs": [], "by_t": {}}
    asks = []
    import scratch
    td_one = Path(scratch.folder(prefix="orchard-one-version-"))

    def store(t_, size_, lo_, hi_, sl_=None):                                  # the store: the same slots, its numbers 1000 on: a rewrite the cube has not taken
        sl_ = (st, en) if sl_ is None else sl_
        on = (sl_[1] > (0 if lo_ is None else int(lo_))) & (sl_[0] < (2 ** 62 if hi_ is None else int(hi_)))
        out = {"start": sl_[0][on], "end": sl_[1][on], "seen": np.full(int(on.sum()), candles.WHOLE, dtype=np.int64), "ok": np.ones(int(on.sum()), dtype=bool)}
        for f_ in FIELDS:
            out[f_] = 1000.0 + np.arange(len(sl_[0]))[on]
        return out
    saved = (candles.store_records, candles.cover, candles.reduce, dq._load, candles._cal)
    state = {}

    def cover_(recs, size_, cal_, k0, k1, takes, t1=None, ids=None):
        return ("the store", size_)

    def reduce_(cov, size_, cal_, t0=None, t1=None, parts=(False, True, False), pool=False):
        asks.append((state["name"], int(-1 if t0 is None else t0)))
        return store(state["name"], size_, t0, t1, state.get("slots"))
    held_c = lambda cols: cols["c"].tolist()
    try:
        candles.store_records, candles.cover, candles.reduce, dq._load, candles._cal = (lambda *a_, **k_: []), cover_, reduce_, (lambda: ds), (lambda: cal)
        state["name"] = "A"
        got = candles.rows("A", "1D", a0, int(en[m_held - 1]), EVERY_PART)
        chk("A READER IS ANSWERED BY THE WORLD: the candles the cube holds are the cube's numbers, the store moved under it and not read", held_c(got) == [100.0, 101.0, 102.0] and not asks and got["ok"].all() and got["start"].tolist() == st[:3].tolist() and got["end"].tolist() == en[:3].tolist(), got)
        laying = candles.rows("A", "1D", a0, int(en[m_held - 1]), EVERY_PART, world=ds)
        chk("...THE LAYING ALONE READS THE STORE: a world handed in is the facts a build is making", held_c(laying) == [1000.0, 1001.0, 1002.0] and len(asks) == 1, laying)
        asks.clear()
        past = candles.rows("A", "1D", a0, int(en[-1]), EVERY_PART)
        chk("...WHAT COMES AFTER WHAT THE WORLD HOLDS is the store's, one series in time order: asked from the end of the last slot held", held_c(past) == [100.0, 101.0, 102.0, 1003.0, 1004.0][:n_day] and asks == [("A", int(en[m_held - 1]))] and past["start"].tolist() == st[:n_day].tolist(), (past, asks))
        asks.clear()
        inside = candles.rows("A", "1D", a0, int(st[1]) + 3_600 * XT.NS, EVERY_PART)
        chk("...A MOMENT INSIDE A CANDLE THE CUBE HOLDS WHOLE READS IT AS IT STOOD, never its later numbers: the slots ended by the moment the world's, that one the store's", held_c(inside) == [100.0, 1001.0] and asks == [("A", int(en[0]))], (inside, asks))
        asks.clear()
        mid = candles.rows("A", "1D", int(st[1]) + 1, int(en[1]), EVERY_PART)
        chk("...a candle overlapping the stretch's start comes whole, as ever", held_c(mid) == [101.0] and not asks, mid)
        gap = candles.rows("B", "1D", a0, int(en[m_held - 1]), EVERY_PART)
        chk("...a slot the name has no candle in is no candle", held_c(gap) == [200.0, 202.0] and gap["start"].tolist() == [int(st[0]), int(st[2])], gap)
        state["name"] = "OTHER"
        other = candles.rows("OTHER", "1D", a0, int(en[m_held - 1]), EVERY_PART)
        state["name"] = "A"
        pooled = candles.rows("A", "1D", a0, int(en[m_held - 1]), EVERY_PART, True)
        chk("...A NAME THE CUBE DOES NOT LAY and a pooled ask (its candles are not the cube's slots) read the store", held_c(other)[0] == 1000.0 and held_c(pooled)[0] == 1000.0, (other, pooled))
        after_all = candles.rows("A", "1D", int(en[m_held - 1]), int(en[-1]), EVERY_PART)
        chk("...a stretch wholly past what the world holds is the store's", held_c(after_all) == [1003.0, 1004.0][:n_day - m_held], after_all)
        # at any other size, the universes' cube, the parts of the trading day asked
        h_sl = XT.slots(cal, a0, int(en[0]), hour, EVERY_PART)
        h_st, h_en = np.array([s_ for s_, _e in h_sl], dtype=np.int64), np.array([e_ for _s, e_ in h_sl], dtype=np.int64)
        h_cells = np.full((1, len(h_st), len(FIELDS)), 7.0)
        cube_was = globals()["cube"]
        globals()["cube"] = lambda size_: {"cube": h_cells, "row": {"A": 0, "NOTLAID": 0}, "laid": {"A": "its inputs"}, "starts": h_st, "ends": h_en, "reach": int(h_en[-1])} if size_ == hour else None
        state["slots"] = (h_st, h_en)
        try:
            every = candles.rows("A", hour, a0, int(en[0]), EVERY_PART)
            session = candles.rows("A", hour, a0, int(en[0]), candles.SESSION)
            state["name"] = "NOTLAID"
            unlaid = candles.rows("NOTLAID", hour, a0, int(en[0]), EVERY_PART)
            state["name"] = "A"
            none_two = laid_through(ds, XT.size_named(2, "hour"))
            at_hour, at_day = laid_through(ds, hour), laid_through(ds, "1D")
        finally:
            globals()["cube"] = cube_was
            state.pop("slots")
        n_ses = int(candles._keys(cal, h_st, h_en, hour, candles.SESSION, False)[2].sum())
        other_size = td_one / "world"
        (other_size / "1-month").mkdir(parents=True)
        cells_o = np.memmap(other_size / "1-month" / "c.bin", dtype=np.float64, mode="w+", shape=(1, 1, len(FIELDS)))
        del cells_o
        (other_size / "1-month" / (UNIVERSES_SET + ".json")).write_text(json.dumps({"size": "1M", "names": ["A"], "laid": {"A": "x"}, "starts": [0], "ends": [1], "reach": 1, "file": "c.bin", "shape": [1, 1, len(FIELDS)], "read_from": 0, "laid_from": {}, "built": "b", "facts_built": "f"}))
        (other_size / "facts~f.json").write_text(json.dumps({"built": "f", "securities": []}))   # the facts it names: a cube's units are read at its load
        world_was = globals()["WORLD"]
        globals()["WORLD"] = other_size
        _CUBES.clear()
        try:
            its_own, another = cube("1M"), cube("1m")
        finally:
            globals()["WORLD"] = world_was
            _CUBES.clear()
        chk("A CUBE IS OF THE SIZE IT SAYS: the disk's folders know no case, so the folder of one size can be another's: a cube answers for its own size and never for the other", its_own is not None and another is None, (its_own is not None, another is not None))
        del its_own, another
        chk("...AT ANY OTHER SIZE the universes' cube answers for the names it has laid, the parts of the trading day asked; a name in its rows but not laid reads the store", every["c"].tolist() == [7.0] * len(h_st) and session["c"].tolist() == [7.0] * n_ses and 0 < n_ses < len(h_st) and unlaid["c"][0] >= 1000.0, (len(h_st), every["c"].tolist()[-3:], session["c"].tolist(), n_ses, unlaid["c"][:2]))
        chk("...HOW FAR THE WORLD HOLDS is its cube's end at each size, and at a size no cube holds the world's last candle: what it has read, never a claim about the vendor", at_hour == int(h_en[-1]) and at_day == int(en[m_held - 1]) and none_two == int(en[m_held - 1]), (at_hour, at_day, none_two))
        rows_view = np.array([mx["row"]["A"]], dtype=np.int64)
        V = Matrix("full", 0.0, "1D", EVERY_PART, a0, int(en[m_held - 1]), ["A"], st[:m_held], en[:m_held], FIELDS, cells, rows_view, 0, np.ones((1, m_held), dtype=bool), np.arange(m_held), True)
        chk("THE SEAM: chart and map read one version: a name's one accessor and a view of the cube say the same numbers on every candle the world holds, though the store says others", V.vals("c", 0, m_held, masked=False)[0].tolist() == held_c(candles.rows("A", "1D", a0, int(en[m_held - 1]), EVERY_PART)))
    finally:
        candles.store_records, candles.cover, candles.reduce, dq._load, candles._cal = saved


def _cube_reads(src):
    """The places a source reads a cube's cells: a subscript of "cube" read (not written), a .get("cube"), a _cube attribute - [line]."""
    import ast
    out = []
    for n in ast.walk(ast.parse(src)):
        if isinstance(n, ast.Subscript) and isinstance(n.slice, ast.Constant) and n.slice.value == "cube" and isinstance(n.ctx, ast.Load):
            out.append(n.lineno)
        elif isinstance(n, ast.Attribute) and n.attr == "_cube":
            out.append(n.lineno)
        elif isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and n.func.attr == "get" and n.args and isinstance(n.args[0], ast.Constant) and n.args[0].value == "cube":
            out.append(n.lineno)
    return sorted(out)


def _no_world_selftest(chk):
    """NO WORLD ON THE MACHINE YET, where it is born: load_world over a folder holding no facts and no matrix raises NoWorldYet, transient, its
    words holding the cause (the file not found) - so an ask failing on it is asked again by itself."""
    import scratch
    g = globals()
    saved = (g["facts_path"], g["matrix_json"])
    with scratch.block() as d_:
        g["facts_path"] = lambda: Path(d_) / "facts.json"
        g["matrix_json"] = lambda size, set_name=SET: Path(d_) / (set_name + ".json")
        try:
            load_world(None)                                        # the size names only the matrix's file, which holds nothing here
            got = None
        except Exception as ex:
            got = ex
        finally:
            g["facts_path"], g["matrix_json"] = saved
    chk("NO WORLD YET IS BORN WHERE THE WORLD IS LOADED: over a folder with no facts and no matrix, load_world raises NoWorldYet, transient, its words holding the file not found",
        isinstance(got, NoWorldYet) and getattr(got, "transient", False) is True and "facts.json" in str(got), repr(got))


def _location_selftest(chk):
    """A WORLD IS KEYED BY WHAT MADE IT (2026-12-21): the curated facts' id is their text's - the same content with either line endings one id,
    other content another; this code's world is the root of every world / its builder's short id, and the registry of locations says the owner's."""
    import scratch
    with scratch.block() as d_:
        lf, crlf, other = Path(d_) / "lf.json", Path(d_) / "crlf.json", Path(d_) / "other.json"
        lf.write_bytes(b'{"A": [\n  "2024-01-02"\n]}\n')
        crlf.write_bytes(b'{"A": [\r\n  "2024-01-02"\r\n]}\r\n')
        other.write_bytes(b'{"A": [\n  "2024-01-03"\n]}\n')
        ids = (_text_id((lf, Path(d_) / "absent")), _text_id((crlf, Path(d_) / "absent")), _text_id((other, Path(d_) / "absent")))
    chk("THE CURATED FACTS ARE KEYED BY THEIR CONTENT, NOT A CHECKOUT'S LINE ENDINGS: the same text with LF and with CRLF one id, other text another",
        ids[0] == ids[1] and ids[0] != ids[2], ids)
    at = location()
    chk("THIS CODE'S WORLD IS THE ROOT OF EVERY WORLD / ITS BUILDER'S SHORT ID, AND THE REGISTRY OF LOCATIONS ASKS IT: one folder for this builder, named by it, never by a person",
        at.parent == paths.WORLDS and at.name == hashlib.sha256(builder().encode("utf-8")).hexdigest()[:16] and paths.locations()["world"][0] == at, (str(at), builder()[:40]))


def _built_from_selftest(chk):
    """NOTHING IS BUILT WHEN NOTHING THE BUILD READS MOVED, the whole path for real on a hand machine: the market's replies kept, the store brought
    up, the identity ledger asked of a hand source, the facts built, the matrix laid - then one thing moved at a time, and what stale() says, what
    build() did and what the world then holds."""
    import scratch
    import candles
    import candle_store as cs
    import candles_archive as arc
    import identity as idn
    import ingest
    import kept
    import pandas as pd
    import sp500_universe as spu
    G, cal = globals(), XT.Calendar.xnys()
    S = [d for d in cal.dates if d >= "2020-01-02"][:8]
    fk = ingest._Fake(S)
    when = {}
    out = {}
    td = Path(scratch.folder(prefix="orchard-built-from-"))
    P_ = ("ARCHIVE", "DERIVED", "REF", "EARN", "QUARTERS", "INDEX_LIST", "INGEST", "KEPT")
    was_p, was_i = {n: getattr(paths, n) for n in P_}, {n: getattr(ingest, n) for n in P_ if hasattr(ingest, n)}
    was = (G["WORLD"], ingest.START, ingest.latest_expected_session, XT.now, XT.frozen, idn.IDENT, reference.record, spu._load, G["build_facts"], candles._held, ingest.live_tail)
    sweep_was = idn.SWEEP
    built = []
    ref_reads = []                                                             # the statements read, by name
    bare = lambda f: {k: v for k, v in f.items() if k != "built"}

    def anew():
        """THE FACTS BUILT FROM NOTHING over the same answers: no facts beside them, no price kept, and of the ledger what the source said alone (identity._evidence: the answers, the gaps not
        listed through), what its files say was made of them gone. Nothing is asked: what it cannot show is a day the source was never asked about."""
        was_ = (G["WORLD"], paths.KEPT, idn.IDENT)
        bare_ledger = td / "anew ledger" / str(len(out))
        bare_ledger.mkdir(parents=True)
        for p_ in idn.IDENT.glob("[!_]*.json"):
            said_ = fileio.read_json(p_)
            if "asked" in said_:
                said_.update(segments=[{"from": "", "to": "", "id": {"name": "not read"}, "ids": []}], boundaries=[{"last": a_, "first": b_, "kind": "unlisted", "before": {}, "after": {}} for a_, b_ in idn._evidence(said_)[1]])
            fileio.write_json(bare_ledger / p_.name, said_)
        G["WORLD"], paths.KEPT, idn.IDENT = td / "anew" / str(len(out)), td / "anew kept" / str(len(out)), bare_ledger
        for d_ in (idn._TOLD, idn._HELD):
            d_.clear()
        try:
            return bare(whole(log=lambda *_: None, holds=lambda *names: "cache" not in names))
        finally:
            G["WORLD"], paths.KEPT, idn.IDENT = was_
            for d_ in (idn._TOLD, idn._HELD):
                d_.clear()

    def unlike_the_files():
        """Where the prices the facts read from the market's frames and the store's files of the same candles differ."""
        S_ = ingest.sessions()
        closes, ranges, _held, _m = _priced(S_, None, lambda *_: None)
        starts, store, unlike = [a_ for a_, _b in _spans(S_)], ingest.places()[1], []
        cols = [cs.FIELDS.index(f_) for f_ in ("start", "h", "l", "c")]
        for t_ in cs.scopes(CUT[0], store):
            rows = [x_ for x_ in cs.read_ints(CUT[0], t_, store)[:, cols].tolist() if x_[3] != cs.NULL]
            dash = t_.replace(".", "-")
            jx, c_ = closes.get(dash, ([], []))
            mine = [[starts[j_], ranges[dash][0][i_], ranges[dash][1][i_], c_[i_]] for i_, j_ in enumerate(jx)]
            if mine != [[x_[0]] + [x_[i_ + 1] / cs.SCALES[f_] for i_, f_ in enumerate("hlc")] for x_ in rows]:
                unlike.append((t_, mine, rows))
        return unlike
    ledger_files = lambda: sorted((p_.name, p_.stat().st_mtime_ns, p_.stat().st_size) for p_ in idn.IDENT.glob("*")) if idn.IDENT.exists() else []

    def say(d, edit=None):
        """One session of the whole market answered once it settled, `edit`ed, and taken in by the store."""
        at = XT.et(cal.dates[cal.index(d) + 1], "02:00") // XT.NS
        bars = [fk.bar(t, d) for t in fk.tickers]
        arc.add(dict(fk.grouped(d), asked_at=at, got_at=at, pages=[json.dumps({"results": edit(bars) if edit else bars}).encode()]))
        cs.refresh_market(CUT[0])

    def bar_of(t, **k):
        return lambda bars: [dict(b, **{f: b[f] + x for f, x in k.items()}) if b["T"] == t else b for b in bars]

    def feed(rows, at):
        f = paths.INGEST / "splits_feed.json"
        fileio.write_json(f, {"rows": rows})
        os.utime(f, (at, at))

    def step(k):
        """What stale() says, what one build then did, and what stands after it."""
        said, n0, t0 = stale(), len(built), max((fileio.read_json(p)["built"] for p in location().glob("facts~*.json")), default=None)
        lines, files_was = [], ledger_files()
        ref_reads.clear()
        r = build(log=lines.append, fetch=fk)
        stated_ = sorted(ref_reads)
        f, mx = load_world(CUT[0])
        C = {x: np.array(mx["cube"][:len(mx["ids"]), :len(mx["starts"]), FIELDS.index(x)]) for x in ("h", "v")}
        out[k] = {"said": said, "whole": len(built) - n0, "r": r, "kept": load_facts()["built"] == t0, "after": stale(), "v": {t: C["v"][i] for t, i in mx["row"].items()}, "h": {t: C["h"][i] for t, i in mx["row"].items()}, "lines": lines, "anew": anew() == bare(load_facts()), "unlike": unlike_the_files(), "ledger": ledger_files() == files_was, "stated": stated_,
                  "frames": [int(x_.split(" sessions, ")[1].split()[0]) for x_ in lines if " of them from their frames" in x_],
                  "splits": {x["t"].split("@")[0]: len(x["split_moments"]) for x in f["securities"]}, "agree": (load_facts()["built"], mx["facts_built"], f["built"], fileio.read_json(reads_path())["facts"]),
                  "sessions": (fileio.read_json(_world_matrix())["sessions"], fileio.read_json(reads_path())["read"][SESSIONS], _sessions_held())}
    try:
        for n in P_:
            setattr(paths, n, td / n.lower())
            if n in was_i:
                setattr(ingest, n, td / n.lower())
        for n in ("REF", "EARN", "QUARTERS", "INDEX_LIST", "INGEST"):
            getattr(paths, n).mkdir()
        cs._MARKET.clear()
        G["WORLD"], ingest.START, idn.IDENT = td / "world", S[0], td / "ident"
        ingest.latest_expected_session = lambda now_utc=None: when["d"]
        XT.frozen, XT.now = (lambda: False), (lambda: XT.moment(when["t"]))

        def refuses(*a, **k):
            raise RuntimeError("the rig asked the archive or the feed: %r" % (a,))
        candles._held, ingest.live_tail = refuses, refuses
        refs = {}
        reference.record = lambda t, since=None: None if (ref_reads.append(t), t == "CCC")[1] else {"name": t + refs.get(t, " Inc."), "type": "CS", "sic": "1", "cik": "1", "active": True, "exchange": "XNYS", "weighted_shares": 1e6, "class_shares": None}
        spu._load = lambda: {"written": int(XT.stretch(cal, S[0], S[0])[1]), "members": pd.DataFrame([("AAA", "AAA Inc.", "Energy", 1)], columns=["sym", "Security", "GICS Sector", "CIK"]), "changes": []}
        whole = G["build_facts"]
        landing = []                                                           # what lands while the facts are built
        G["build_facts"] = lambda **k: (built.append(1), whole(**k), [f() for f in landing])[1]

        def clock(k):
            when.update(t=XT.et(cal.dates[cal.index(S[k]) + 1], "03:00"), d=S[k])
        roots_ = _facts_roots()
        for d_ in (idn._TOLD, idn._HELD):
            d_.clear()
        code_was = kept._made(roots_, False, ())
        clock(5)
        for d in S[:6]:
            say(d)
        feed({}, 1000.0)
        for t in ("AAA", "BBB"):
            (paths.REF / (t + ".json")).write_text("{}", encoding="utf-8")
            os.utime(paths.REF / (t + ".json"), (1000.0, 1000.0))
        step("first")
        idn.held()                                                             # the ledger in this process's memory
        code_now = kept._made(roots_, False, ())
        step("still")
        say(S[5], bar_of("AAA", v=500.0))                                     # late prints: the newest session's volume, as the vendor says it again each hour
        step("volume")
        say(S[2], bar_of("BBB", h=0.25))                                      # a high of an old session, at no boundary: read, and no fact made of it
        step("high")
        feed({"BBB": [[S[4], 1.0, 2.0, "s1"]]}, 900.0)                        # a 2-for-1 the prices do not show yet: read, and applied to nothing
        step("feed")
        fk.post_split["BBB"] = {"from": S[4], "factor": 0.5}
        say(S[4])                                                              # the close across it restated: the split now shows
        say(S[5], bar_of("AAA", v=500.0))
        step("close")
        (paths.REF / "AAA.json").write_text("{ }", encoding="utf-8")
        refs["AAA"] = " Ltd."
        step("statement")
        say(S[3], lambda bars: [x_ for x_ in bars if x_["T"] != "CCC"])        # a name gone from an old session's answer: an absence in its record, asked about
        step("gone")
        say(S[3])
        step("back")
        feed({"BBB": [[S[4], 1.0, 2.0, "s1"]], "CCC": [[S[3], 1.0, 1.0001, "s2"]]}, 800.0)
        os.utime(paths.REF / "AAA.json", (1100.0, 1100.0))                     # a statement moved in the same pass as the feed, and says something else
        refs["AAA"] = " PLC"
        step("both")
        clock(6)
        say(S[6])
        step("session")
        facts_path().write_text("{torn", encoding="utf-8")
        for p_ in paths.kept_dir("facts").glob("prices~*.npz"):
            p_.write_bytes(p_.read_bytes()[:200])
        step("torn")
        reads_path().unlink()
        step("unnamed")
        idn.SWEEP = 0                                                          # every ticker taken on trust since its first sessions is due: asked again inside the time given, none of it held the build
        fk.calls.clear()
        none_left, n_none = ask_due(time.time() - 1, fk), len(fk.calls)
        who_was = fk.identity
        fk.identity = lambda t, d: dict(who_was(t, d), **({"composite_figi": "FAKEFIGI-TOOK", "cik": "77"} if t == "BBB" and d >= S[6] else {}))
        swept = ask_due(time.time() + 600, fk)
        out_due = (none_left, n_none, swept)
        step("again")
        clock(7)
        say(S[7])
        landing.append(lambda: os.utime(paths.REF / "BBB.json", (1200.0, 1200.0)))
        step("during")
        arc_was, paths.ARCHIVE = paths.ARCHIVE, td / "no archive"               # an archive that keeps the market's sessions no more as whole replies
        ingest.ARCHIVE = paths.ARCHIVE
        cs._MARKET.clear()
        try:
            unheld = "read"
            _priced(S, None, lambda *_: None)
        except NoWholeMarket as ex_:
            unheld = str(ex_)
        paths.ARCHIVE = ingest.ARCHIVE = arc_was
    except Exception as ex:
        import traceback
        out["error"] = "%s: %s %s" % (type(ex).__name__, ex, traceback.format_exc()[-2500:])
    finally:
        for n, v in was_p.items():
            setattr(paths, n, v)
        for n, v in was_i.items():
            setattr(ingest, n, v)
        G["WORLD"], ingest.START, ingest.latest_expected_session, XT.now, XT.frozen, idn.IDENT, reference.record, spu._load, G["build_facts"], candles._held, ingest.live_tail = was
        idn.SWEEP = sweep_was
        for d_ in (idn._TOLD, idn._HELD, cs._MARKET):
            d_.clear()
    if "error" in out:
        chk("NOTHING IS BUILT WHEN NOTHING THE BUILD READS MOVED: the rig ran", False, out["error"])
        return
    does = lambda k: (out[k]["said"], out[k]["whole"], out[k]["kept"], out[k]["after"], out[k]["r"].get("matrix") is not None)
    chk("THE FACTS NAME WHAT THEY WERE BUILT FROM: a first build stands, and asked again with nothing moved it is owed nothing and builds nothing, no line said",
        does("first")[0] == ("facts", "no facts yet") and out["first"]["after"] is None and does("still") == (None, 0, True, None, False) and out["still"]["lines"] == [], (does("first"), does("still"), out["still"]["lines"]))
    chk("A VOLUME RESTATED BUILDS NO FACTS, AND THE MATRIX ITS CELL IS IN FOLLOWS: what moved said in words, the facts' stamp as it was, the cell the store's new number",
        does("volume") == (("matrix", "the volume of %s restated for 1 name" % S[5]), 0, True, None, True) and out["volume"]["v"]["AAA@" + S[0]][5] == out["still"]["v"]["AAA@" + S[0]][5] + 500.0, (does("volume"), out["volume"]["lines"]))
    chk("A HIGH RESTATED IS READ BY THE FACTS: they are built, and since they say what they said they are the same facts - the stamp every view names is not moved; the matrix's cell follows",
        does("high") == (("facts", "the high of %s restated for 1 name" % S[2]), 1, True, None, True) and out["high"]["h"]["BBB@" + S[0]][2] == out["still"]["h"]["BBB@" + S[0]][2] + 0.25, does("high"))
    chk("A NEW SPLIT RECORD IS THE WHOLE BUILD'S: it is in no source's statement, so it is never restated away - one the prices do not show is applied to nothing",
        out["feed"]["said"] == ("facts", "the split feed moved") and out["feed"]["whole"] == 1 and out["feed"]["after"] is None and "restated" not in out["feed"]["r"] and out["feed"]["splits"]["BBB"] == 0, (does("feed"), out["feed"]["splits"]))
    chk("A CLOSE RESTATED REACHES THE SPLITS: the closes across its day restated, the split the feed held is applied, by a whole build",
        out["close"]["said"][0] == "facts" and "close of %s restated for 1 name" % S[4] in out["close"]["said"][1] and out["close"]["whole"] == 1 and not out["close"]["kept"] and out["close"]["splits"]["BBB"] == 1 and out["close"]["after"] is None, (does("close"), out["close"]["splits"]))
    chk("...the feed and a statement moved in one pass: the whole build, both said", out["both"]["whole"] == 1 and out["both"]["said"] == ("facts", "the split feed moved; the reference statements of 1 name moved (AAA)") and out["both"]["after"] is None, does("both"))
    chk("A NEW SESSION IS BUILT, by its name", out["session"]["said"] == ("facts", "%s taken in" % S[6]) and out["session"]["whole"] == 1 and not out["session"]["kept"] and out["session"]["after"] is None, does("session"))
    chk("A FACTS FILE THAT CANNOT BE READ IS BUILT AGAIN, and facts beside which nothing says what they were built from are built again, the same facts",
        out["torn"]["said"][0] == "facts" and "cannot be read" in out["torn"]["said"][1] and out["torn"]["whole"] == 1 and out["torn"]["after"] is None
        and does("unnamed")[:4] == (("facts", "what they were built from is not known"), 1, True, None), (does("torn"), does("unnamed")))
    chk("A SOURCE THAT MOVES WHILE THE FACTS ARE BUILT HIDES NO MATRIX: the matrix is laid for the facts that stand, in the same pass, and the move is owed to the next",
        out["during"]["whole"] == 1 and out["during"]["r"].get("matrix") is not None and out["during"]["after"] == ("facts", "the reference statements of 1 name moved (BBB)"), does("during"))
    chk("WHO NAMES THE FACTS AGREES: after every step the newest facts, the matrix's json, the facts a reader loads with it and what stands beside them name one version, and the matrix and the facts name each session by one frame, the store's",
        all(len(set(o["agree"])) == 1 and o["sessions"][0] == o["sessions"][2] for o in out.values()) and all(o["sessions"][1] == o["sessions"][2] for k, o in out.items() if o["whole"]), {k: (o["agree"], [len(x) for x in o["sessions"]]) for k, o in out.items()})
    chk("WHAT IS UPDATED EQUALS WHAT IS BUILT FROM NOTHING: after every move - a session taken in, a volume, a high and a close restated, a split, a statement, a name gone from a session and back in it, a "
        "ticker asked again, files torn - the facts that stand are the facts built with nothing kept and the ledger made anew from the answers it holds, field for field", all(o["anew"] for o in out.values()), [k for k, o in out.items() if not o["anew"]])
    chk("THE FACTS' CODE IS THE CODE'S, never what a process has read: walked anew with the ledger in memory it is the id it was with none", code_now == code_was, (code_was, code_now))
    chk("TWO READERS OF ONE FACT AGREE: the prices the facts read from the market's frames are the store's files', after every move", not any(o["unlike"] for o in out.values()), {k: o["unlike"][:1] for k, o in out.items() if o["unlike"]})
    chk("ONLY WHAT MOVED IS READ: from nothing every session's frame; then a volume no fact follows and a high restated two, a split feed's record none, two sessions said again two, a name gone one, a new session one - and all of them where what was kept cannot be read",
        {k: out[k]["frames"] for k in ("first", "high", "feed", "close", "gone", "session", "torn", "unnamed")} == {"first": [6], "high": [2], "feed": [0], "close": [2], "gone": [1], "session": [1], "torn": [7], "unnamed": [0]}, {k: o["frames"] for k, o in out.items()})
    chk("A QUIET SESSION WRITES NO FILE OF THE LEDGER, and no statement is read again for it but the one of a name the reference says nothing of; from nothing every one is read",
        out["session"]["ledger"] and out["session"]["stated"] == ["CCC"] and len(out["first"]["stated"]) == 5, {k: (o["ledger"], o["stated"]) for k, o in out.items()})
    chk("A STATEMENT THAT SAYS SOMETHING ELSE is stated by its own record alone", out["statement"]["r"].get("restated") == 1 and out["statement"]["whole"] == 0 and out["statement"]["after"] is None, does("statement"))
    chk("A TICKER ONLY DUE IS ASKED OUTSIDE THE BUILD, in the time given: none of it, nobody is asked; asked, an answer that names another security owes the facts a build that cuts the record at its day",
        out_due[0] is None and out_due[1] == 0 and out_due[2]["asked"] == out_due[2]["due"] == 5 and out_due[2]["left"] == 0 and out["again"]["said"] == ("facts", "the identity ledger of 1 name moved (BBB)") and out["again"]["whole"] == 1
        and "BBB@" + S[6] in out["again"]["v"] and out["again"]["after"] is None, (out_due, does("again"), sorted(out["again"]["v"])))
    chk("WHERE THE ARCHIVE KEEPS NO WHOLE-MARKET REPLY OF THESE CANDLES NOTHING IS KNOWN, said in words, and no other reply is read in its place", unheld.startswith("the archive keeps no whole-market replies of"), unheld)


def _clock_selftest(chk):
    """THE CLOCK read_now SAYS IS THIS CODE'S OWN CUT'S, never a file's word: over a folder holding no matrix, with nothing shared moved, the
    clock a nanosecond before a trading day's candle at CUT ends and at its end - given both times, moved by the end's passing alone, the end
    itself at it, and what candles.last_ended answers at CUT."""
    import scratch
    import candles
    import ingest
    g = globals()
    cal = XT.Calendar.xnys()
    day = [d for d in cal.dates if d >= "2024-03-05"][0]
    end = int(XT.span(cal, int(XT.parts_ns(cal, day)[1]), CUT[0])[1])          # the end of the candle at CUT that the day's session lies in
    saved = (g["matrix_json"], g["_reads"], ingest.store_status, XT.now, XT.frozen)
    got = {}
    with scratch.block() as d_:
        g["matrix_json"] = lambda size, set_name=SET: Path(d_) / (set_name + ".json")
        g["_reads"] = lambda root=None: {}
        ingest.store_status = lambda root=None: {"through": "the rig's"}
        XT.frozen = lambda: False
        try:
            for k, at in (("before", end - 1), ("at", end)):
                XT.now = lambda at=at: XT.moment(at)
                got[k] = read_now()["clock"]
                got[k + " cut"] = candles.last_ended(*CUT)
        except Exception as ex:
            got["error"] = "%s: %s" % (type(ex).__name__, ex)
        finally:
            g["matrix_json"], g["_reads"], ingest.store_status, XT.now, XT.frozen = saved
    chk("THE CLOCK IS THE CODE'S OWN CUT'S: with no matrix on disk and nothing shared moved, read_now's clock is given a nanosecond before a candle at CUT ends and "
        "at its end, moved by that end's passing alone (the end itself at it), and is candles.last_ended at CUT",
        "error" not in got and got["before"] is not None and got["at"] == end and got["before"] != got["at"]
        and got["before"] == got["before cut"] and got["at"] == got["at cut"], got)


def _one_home_selftest(chk):
    """THE CELLS HAVE ONE HOME (the comment over THE UNITS OF A CELL): no file in library/ or app/ but this one reads a cube's cells."""
    hand = 'a = mx["cube"][0]\nb = M._cube\nc = C.get("cube")\nd = {"cube": cells}\nmx["cube"] = cells\n'
    chk("THE CELLS HAVE ONE HOME, the reader of the tree: a hand source's three reads of a cube's cells found (a subscript, an attribute, a get), its dict and its write not",
        _cube_reads(hand) == [1, 2, 3], _cube_reads(hand))
    here = Path(__file__).resolve()
    found = []
    for root in (here.parent, here.parent.parent / "app"):
        for f in sorted(root.rglob("*.py")):
            if f.resolve() == here or "__pycache__" in f.parts:
                continue
            found += ["%s:%d" % (f.relative_to(here.parent.parent).as_posix(), ln) for ln in _cube_reads(f.read_text(encoding="utf-8"))]
    chk("THE CELLS HAVE ONE HOME: no file in library/ or app/ but world.py reads a cube's cells (a reader elsewhere asks a door here, so the units known at now cannot be forgotten)",
        not found, ", ".join(found))


def _newest_selftest(chk):
    """THE NEWEST CANDLE IS THE VENDOR'S, checked by construction: a hand world of three candles whose facts were built from four sessions
    (the fourth held by the store, its candle not yet in the world). The newest candles are the vendor's for one living security; carry a
    split dated after them for another (SNDK's: $12.31 served where the vendor's close was $886.51); lack the vendor's candle for a third;
    a renamed security is read under the ticker it carried at its newest candle; one whose life ended is never asked. And JOB's: a reverse
    split executed at the open of the fourth session re-bases the world's three candles x30, rightly, and the vendor's newest candle - the
    fourth, in the new units - is the one compared, read through the one accessor from the store where the world does not hold it."""
    import candles as _cn
    import dataset_query as dq
    cal = XT.Calendar.xnys()
    size_ = XT.size_named(1, "hour")                                           # any size: the rule is the same at every one
    a0, b0 = XT.stretch(cal, "2024-03-04", "2024-03-04")
    sl = XT.slots(cal, a0, b0, size_, EVERY_PART)[:4]
    s4, e4 = np.array([s_ for s_, _e in sl], dtype=np.int64), np.array([e_ for _s, e_ in sl], dtype=np.int64)
    st, en = s4[:3], e4[:3]                                                    # the world holds three; the facts were built from four
    names = ["L", "S", "G", "R", "D", "J"]
    served = {"L": [10.0, 11.0, 12.0], "S": [12.0, 12.2, 886.51 / 72], "G": [5.0, 5.0, 5.0], "R": [7.0, 7.0, 7.0], "D": [3.0, 3.0, 1.0],
              "J": [0.1842 * 30, 0.1894 * 30, 0.1949 * 30]}
    cells = np.full((len(names), len(st), len(FIELDS)), np.nan)
    for i_, t_ in enumerate(names):
        cells[i_, :, :] = np.array(served[t_])[:, None]
    mx = {"size": size_, "cube": cells, "row": {t_: i_ for i_, t_ in enumerate(names)}, "starts": st, "ends": en}
    rec = lambda t_, stretches, ended=None: {"t": t_, "life": [int(st[0]), ended], "row": names.index(t_), "first": 0, "last": len(st) - 1, "stretches": stretches}
    whole = lambda lab: [[lab, int(s4[0]), int(e4[-1])]]
    recs = [rec("L", whole("L")), rec("S", whole("SNDK")), rec("G", whole("G")), rec("R", [["OLD", int(s4[0]), int(e4[0])], ["NEW", int(s4[1]), int(e4[-1])]]),
            rec("D", [["D", int(s4[0]), int(e4[2])]], int(e4[2])), rec("J", whole("JOB"))]
    ds = {"matrix": mx, "mtime": ("newest", 1), "recs": recs, "by_t": {r_["t"]: r_ for r_ in recs}}
    vend = {"L": [(2, 12.0)], "SNDK": [(2, 886.51)], "NEW": [(2, 7.0)], "OLD": [(0, 70.0)], "D": [(2, 3.0)], "JOB": [(2, 0.1949), (3, 5.70)]}   # the store, as traded
    asked, stored = [], []

    def vendor(size_v, stretches, t0, t1):
        best = None
        for lab, a_, b_ in stretches:
            lo, hi = max(int(t0), int(a_)), min(int(t1), int(b_))
            if lo >= hi:
                continue
            asked.append((lab, lo, hi))
            for k_, c_ in vend.get(lab, []):
                if lo <= int(s4[k_]) < hi and (best is None or int(s4[k_]) > best[0]):
                    best = (int(s4[k_]), int(e4[k_]), c_, lab)
        return best

    def store(sid, ds_, cal_, size_s, t0, t1, *rest, **_past):                         # the store's candles where the world holds none: JOB's fourth, as traded
        stored.append((sid, int(t0), int(t1)))
        out = _cn._empty_rows(ok=True)
        if sid == "J" and int(t0) <= int(s4[3]) < int(t1):
            out = {"start": s4[3:4], "end": e4[3:4], "ok": np.ones(1, dtype=bool), **{f: np.array([5.70]) for f in _cn.FIELDS}}
        return out
    load_was, stored_was = dq._load, _cn._stored
    try:
        dq._load, _cn._stored = (lambda: ds), store
        got = newest_differs(ds, vendor)
    finally:
        dq._load, _cn._stored = load_was, stored_was
    chk("THE NEWEST CANDLE IS THE VENDOR'S, the guard at the seam of the raw store and the prepared candles: each living security's newest candle of the sessions its facts were built "
        "from, read through the one accessor, against the vendor's close for it - one that agrees passes; SNDK's, a split dated after it applied ($12.31 served, $886.51 the vendor's), "
        "differs by x1/72; a security the vendor's store holds no candle of differs (listed first); a renamed security is read under the ticker it carried there (NEW, never OLD); a "
        "security whose life ended is not asked",
        [(d_["t"], d_["vendor"]) for d_ in got] == [("G", None), ("S", 886.51)] and abs(got[1]["factor"] - 1 / 72) < 1e-12 and got[1]["start"] == int(st[-1]) // 1_000_000
        and not any(l_ in ("D", "OLD") for l_, _a, _b in asked) and any(l_ == "NEW" for l_, _a, _b in asked), (got, asked))
    chk("THE VENDOR'S NEWEST, NOT THE WORLD'S (JOB, OFAL, NCI): a reverse split at the open of a session the facts were built from and the world does not hold yet re-bases the world's "
        "newest candle x30, rightly; the guard compares the vendor's newest candle - that session's, in the new units ($5.70) - read through the one accessor from the store, and finds "
        "no difference (the world's newest would have read x30); every ask runs to the end of the sessions the facts were built from",
        "J" not in [d_["t"] for d_ in got] and ("J", int(s4[3]), int(e4[3])) in stored and ("JOB", int(st[-1]), int(e4[-1])) in asked
        and all(hi_ == int(e4[-1]) for l_, _lo, hi_ in asked), (got, asked, stored))


def _rig_hand_reading(peek):
    """A RIG'S ONE ACCESSOR OF CANDLES HELD BY HAND, for the rigs that lay a cube from a hand reader: candles.read_reading,
    candles.reading and candles.reading_moved made from the rig's candles.rows (looked up at each call, so a rig that wraps it is seen) and peek[0] (the same hand
    candles, read without being counted): each trading day's identity a digest of every number the hand holds that day - a change of the
    hand's candles of a day moves that day's identity alone, as a store's would."""
    import candles as _cn
    cal = XT.Calendar.xnys()

    def ids_of(sid, size, t0, t1):
        k0, k1 = _cn.days_for(cal, size, t0, t1)
        firsts, ends = _cn._days(cal, k0, k1)
        out = []
        for a_, b_ in zip(firsts, ends):
            c = peek[0](sid, size, int(a_), int(b_))
            b = np.asarray(c["start"], dtype=np.int64).tobytes() + b"".join(np.asarray(c.get(f, []), dtype=np.float64).tobytes() for f in FIELDS)
            out.append(int.from_bytes(hashlib.blake2b(b, digest_size=8).digest(), "little", signed=True))
        return k0, firsts, np.array(out, dtype=np.int64)

    def read_reading(sid, size, t0, t1, parts, world):
        return _cn.rows(sid, size, t0, t1, parts, False, False, world=world), ids_of(sid, size, t0, t1)

    def reading(sid, size, t0, t1, world):
        return ids_of(sid, size, t0, t1)

    def reading_moved(sid, size, t0, t1, world, held, look):                 # no store to look at: asked every time
        k0, firsts, ids = _cn.reading(sid, size, t0, t1, world)
        differ = np.flatnonzero(held(k0, len(ids)) != ids)
        return int(firsts[differ[0]]) if len(differ) else None
    return read_reading, reading, reading_moved


def _rig_selftest():
    """The matrix laid by hand and the floor over slots by hand."""
    fails = []

    def chk(name, cond, note=""):
        if not cond:
            fails.append(name)
        print(("PASS  " if cond else "FAIL  ") + name, note if not cond else "")
    cal = XT.Calendar.xnys()
    a, b = XT.stretches(cal, [("2024-03-04", "2024-03-08")])[0]
    slots = XT.slots(cal, a, b, "1D", EVERY_PART)
    ss = np.array([s for s, _e in slots], dtype=np.int64)
    cube = np.full((2, len(slots), len(FIELDS)), np.nan)
    cols = {"start": ss[[1, 2, 4]], "o": np.array([1.0, 2.0, 3.0]), "h": np.array([1.5, 2.5, 3.5]), "l": np.array([0.5, 1.5, 2.5]), "c": np.array([1.2, 2.2, 3.2]),
            "v": np.array([10.0, 20.0, 30.0]), "vw": np.array([1.1, 2.1, 3.1]), "n": np.array([1.0, 2.0, 3.0])}
    fl = lay(ss, cols["start"], cols, cube[0])
    chk("THE MATRIX LAID BY HAND: three candles on Tuesday, Wednesday and Friday land on their slots, the first and last slot index 1 and 4, Monday and Thursday stay NaN, the second row untouched",
        fl == (1, 4) and cube[0, 2, FIELDS.index("c")] == 2.2 and np.isnan(cube[0, 0]).all() and np.isnan(cube[0, 3]).all() and np.isnan(cube[1]).all() and cube[0, 4, FIELDS.index("v")] == 30.0, (fl, cube[0, :, 3].tolist()))
    chk("a security with no candles lays nothing (None)", lay(ss, np.empty(0, dtype=np.int64), cols, cube[1]) is None)
    at_ = {d: i for i, d in enumerate(["d0", "d1", "d2", "d3", "d4"])}       # A BOUNDARY'S EVIDENCE BY HAND: T closes $40 on d1; a 4-for-1 is filed on d2, where it trades $9.9 - $10.4; G skips d2
    acr = _across({"T": (np.array([0, 1, 2]), np.array([41.0, 40.0, 10.1])), "G": (np.array([0, 1, 3]), np.array([5.0, 5.0, 5.05]))},
                  {"T": (np.array([41.5, 40.5, 10.4]), np.array([40.5, 39.5, 9.9])), "G": (np.array([5.1, 5.1, 5.2]), np.array([4.9, 4.9, 4.95]))}, at_, {"T": [("d2", 0.25)]}, {})
    e_t, e_g, e_x = acr("T", "d1", "d2"), acr("G", "d1", "d3"), _across({"T": (np.array([0, 1, 2]), np.array([41.0, 40.0, 10.1]))}, {"T": (np.array([41.5, 40.5, 10.4]), np.array([40.5, 39.5, 9.9]))}, at_, {}, {})("T", "d1", "d2")
    chk("WHAT THE STORE SHOWS ACROSS A BOUNDARY: the close before in the units after it ($40 over a 4-for-1 is $10), the first session after trading through it ($9.9 - $10.4), the price across x1.01, no session missed; a session of the calendar between the two is counted; without the split the same session never traded at $40",
        e_t["missed"] == 0 and e_t["through"] is True and abs(e_t["ratio"] - 1.01) < 1e-12 and e_g["missed"] == 1 and e_g["through"] is True and e_x["through"] is False, (e_t, e_g, e_x))
    import scratch
    g = globals()
    world_was = g["WORLD"]
    td = Path(scratch.folder(prefix="orchard-world-pair-"))
    import candles as _cn_r
    reach_real = _cn_r.reached_through
    _cn_r.reached_through = lambda size_, sids_, ds_=None, parts_=EVERY_PART, look=None: XT.horizon(XT.Calendar.xnys())   # the hand names' records reach every candle: the facts' span bounds the lay (the reach's own rig is its section below)
    try:                                                                       # THE WORLD IS ONE VERSION (2026-10-14): a reader loads the cube with the facts it was built from, whatever facts.json says now
        g["WORLD"] = td
        (td / "1-day").mkdir()
        def put_facts(stamp):
            f = {"built": stamp, "through": "2024-03-04", "coverage": {}, "securities": [{"t": "A", "label": "A", "life": [0, None], "labels": [], "splits": [], "split_moments": [], "member": [], "earn": []}]}
            facts_path().write_text(json.dumps(f)); facts_file(stamp).write_text(json.dumps(f))
        def put_matrix(stamp, name):
            cube_p = td / "1-day" / name
            np.zeros((1, 2, len(FIELDS))).tofile(cube_p)
            matrix_json("1D", SET).write_text(json.dumps({"size": "1D", "set": SET, "parts": [1, 1, 1], "shape": [1, 2, len(FIELDS)], "ids": ["A"], "starts": [0, 10], "ends": [10, 20],
                                                           "first": [0], "last": [1], "file": name, "facts_built": stamp, "built": stamp}))
        put_facts("2024-03-05T00:00:01"); put_matrix("2024-03-05T00:00:01", "w~1.bin")
        f1, m1 = load_world("1D", SET); v1 = version("1D", SET)
        put_facts("2024-03-05T00:00:02")                                       # the builder's newer facts land; the cube is minutes away
        f2, m2 = load_world("1D", SET); v2 = version("1D", SET)
        put_matrix("2024-03-05T00:00:02", "w~2.bin")
        f3, m3 = load_world("1D", SET)
        gone = sweep_facts({facts_file("2024-03-05T00:00:02").name})
        chk("THE WORLD IS ONE VERSION: a reader loads the cube with the facts it was built from - the newer facts.json landing before its cube changes nothing (the same pair, the same version), "
            "the new matrix json brings its own facts; the sweep keeps the stamped facts a cube names and removes the rest",
            f1["built"] == "2024-03-05T00:00:01" and m1["facts_built"] == "2024-03-05T00:00:01" and f2["built"] == "2024-03-05T00:00:01" and m2["facts_built"] == "2024-03-05T00:00:01" and v1 == v2
            and f3["built"] == "2024-03-05T00:00:02" and m3["built"] == "2024-03-05T00:00:02" and gone == [facts_file("2024-03-05T00:00:01").name] and facts_file("2024-03-05T00:00:02").exists(),
            (f1["built"], f2["built"], f3["built"], v1 == v2, gone))
        del m1, m2, m3
        # THE SWEEP KEEPS WHAT THE STANDING VIEWS NAME (2026-12-15): every facts stamp a json under the world names (a universes' cube at another
        # size than the matrix's included), the newest, and a file a writer holds open (_hold_facts) - the last by the rule that an open file
        # cannot be removed on this machine, proved here first; a json that cannot be read sweeps nothing; a long-lived reader of a cube whose
        # facts a later sweep removed asks its units of the memory alone (read at its load), never the file
        import contextlib
        import gc
        newest_s, U_s, X_s, H_s = "2024-03-05T00:00:02", "2024-03-05T00:00:03", "2024-03-05T00:00:05", "2024-03-05T00:00:06"
        def put_stamp(stamp, at=None):
            facts_file(stamp).write_text(json.dumps({"built": stamp, "securities": [{"t": "A", "split_moments": [[at, 2.0]] if at else []}]}))
        size_s = XT.size_named(1, "hour")                                     # a universes' cube at a size other than the matrix's
        hour_s = size_folder(size_s)
        hour_s.mkdir()
        np.zeros((1, 1, len(FIELDS))).tofile(hour_s / "u~1.bin")
        cube_json(size_s).write_text(json.dumps({"size": size_s, "names": ["A"], "laid": {"A": "x"}, "starts": [0], "ends": [10], "reach": 10, "shape": [1, 1, len(FIELDS)],
                                               "file": "u~1.bin", "built": U_s, "facts_built": U_s, "laid_from": {"code": "x"}}))
        put_stamp(U_s, 4 * 10 ** 18); put_stamp(X_s); put_stamp(H_s)
        with open(facts_file(X_s), "rb"):
            try:
                facts_file(X_s).unlink()
                rule_s = False
            except PermissionError:
                rule_s = facts_file(X_s).exists()
        with contextlib.ExitStack() as hold_s:
            held_s = _hold_facts(H_s, hold_s)["built"]
            gone_held = sweep_unnamed(newest_s)
            h_stood = facts_file(H_s).exists()
        gone_after = sweep_unnamed(newest_s)
        put_stamp(X_s)
        (hour_s / "torn.json").write_text("{")
        gone_torn = sweep_unnamed(newest_s)
        (hour_s / "torn.json").unlink()
        u_stood = facts_file(U_s).exists()                                    # named by the universes' cube at another size than the matrix's
        if not u_stood:
            put_stamp(U_s, 4 * 10 ** 18)
        _PENDING.pop(U_s, None)
        c_s = globals()["cube"](size_s)
        facts_file(U_s).unlink()                                              # two facts builds and a sweep later: its facts are gone from the disk
        try:
            key_s = c_s["units"].key() == np.array([2.0]).tobytes()
        except FileNotFoundError as e:
            key_s = "read the removed file: %s" % e
        chk("THE SWEEP KEEPS WHAT THE STANDING VIEWS NAME: an open file cannot be removed on this machine (the rule it leans on); the facts every json "
            "under the world names (a universes' cube at another size included), the newest and those a writer holds are kept, the rest removed; one no "
            "longer held goes at the next sweep; a json unread sweeps nothing; a long-lived cube's units are asked of the memory, never the removed file",
            rule_s and u_stood and held_s == H_s and gone_held == [facts_file(X_s).name] and h_stood and gone_after == [facts_file(H_s).name] and gone_torn == []
            and facts_file(X_s).exists() and facts_file(newest_s).exists() and key_s is True,
            (rule_s, u_stood, gone_held, h_stood, gone_after, gone_torn, key_s))
        del c_s
        cube_json(size_s).unlink()
        globals()["cube"](size_s)                                               # the json gone: the process lets go of its map
        gc.collect()
        facts_file(X_s).unlink(missing_ok=True)
        matrix_json_of_rig = next((td / "1-day").glob("*.json"))              # the matrix json the rig wrote above: its size is the one the loader is asked for
        now_was = XT.now_ns                                                    # THE INSTANCE'S MOMENT BOUNDS EVERY READ: the real loader, its clock inside the kept matrix and at its end
        try:
            kept_size = fileio.read_json(matrix_json_of_rig)["size"]
            XT.now_ns = lambda: 15
            _f4, m4 = load_world(kept_size, SET)
            XT.now_ns = lambda: 20
            _f5, m5 = load_world(kept_size, SET)
        finally:
            XT.now_ns = now_was
        chk("THE INSTANCE'S MOMENT BOUNDS EVERY READ (load_world): the clock inside the kept matrix - the world holds the slots ended by it, each row's last slot cut "
            "to them, the cut said; the clock at its last end - the whole matrix, nothing cut",
            list(m4["ends"]) == [10] and list(m4["last"]) == [0] and m4["cut"] is True and list(m5["ends"]) == [10, 20] and list(m5["last"]) == [1] and m5["cut"] is False,
            (list(m4["ends"]), list(m4["last"]), m4["cut"], list(m5["ends"]), m5["cut"]))
        del m4, m5
        # THE UNITS OF A CELL AT NOW (Units, as_known): A split 0.5 at the second of two trading days, its cells every split applied (a close of 50, a volume of 2000) -
        # on a clock at the first's end the split is not known: a price leaves the cube as traded (100), a volume x2, a count as it is, and what was read says
        # its units (read_ids, held_read: the cells' digest plus the factor's); on a clock past it, the cells themselves and their own digests
        stamp_u = "2024-03-05T00:00:03"
        (s0u, e0u), (s1u, e1u) = XT.stretches(XT.Calendar.xnys(), [("2024-03-04", "2024-03-04"), ("2024-03-05", "2024-03-05")])   # two trading days: the split at the second's start
        fu = {"built": stamp_u, "through": "2024-03-05", "coverage": {}, "securities": [{"t": "A", "label": "A", "life": [0, None], "labels": [], "splits": [], "split_moments": [[int(s1u), 0.5]], "member": [], "earn": []}]}
        facts_path().write_text(json.dumps(fu)); facts_file(stamp_u).write_text(json.dumps(fu))
        cells_u = np.array([[[50.0, 50.0, 50.0, 50.0, 2000.0, 50.0, 7.0]] * 2])
        cells_u.tofile(td / "1-day" / "w~3.bin")
        dg_u = _digest_map(td / "1-day" / "w~3.bin", cells_u.shape, "w+")
        dg_u[:] = _digests(cells_u, np.array([s0u, s1u]), FIELDS)
        dg_u.flush()
        del dg_u
        matrix_json(kept_size, SET).write_text(json.dumps({"size": kept_size, "set": SET, "parts": [1, 1, 1], "shape": list(cells_u.shape), "ids": ["A"], "starts": [int(s0u), int(s1u)], "ends": [int(e0u), int(e1u)],
                                                          "first": [0], "last": [1], "file": "w~3.bin", "facts_built": stamp_u, "built": stamp_u}))
        units_read = {}
        try:
            for clock in (int(e0u), int(e1u) + 1):
                XT.now_ns = lambda c_=clock: c_
                _fu, mu = load_world(kept_size, SET)
                Mu = Matrix("full", 0.0, kept_size, (True, True, True), 0, int(mu["ends"][-1]), ["A"], mu["starts"], mu["ends"], FIELDS, mu["cube"], np.array([0]), 0,
                            np.ones((1, len(mu["starts"])), dtype=bool), np.arange(len(mu["starts"])), True, digests=mu["digests"], units=mu["units"])
                units_read[clock] = ({f_: float(Mu.col(f_, 0, masked=False)[0]) for f_ in ("c", "v", "n")}, read_ids(Mu, 1)[0].copy(), _digest_through({"matrix": mu}, "A", kept_size, None)[1],
                                     np.asarray(mu["digests"][0, 0], dtype=np.uint64).copy(), np.asarray(mu["digests"][0, len(mu["ends"]) - 1], dtype=np.uint64).copy())
                hr = held_rows({"matrix": mu}, "A", kept_size, None, None, (True, True, True))
                units_read[clock] = units_read[clock] + ({f_: float(hr[0][f_][-1]) for f_ in ("c", "v", "n")},)
                del Mu, mu
        finally:
            XT.now_ns = now_was
        (v11, id11, held11, own11, last11, hr11), (v25, id25, held25, own25, last25, hr25) = units_read[int(e0u)], units_read[int(e1u) + 1]
        chk("THE UNITS OF A CELL AT NOW (world.Units, as_known): a split after the clock is not known - a price leaves the cube as traded, a volume multiplied back, a count "
            "as it is, and what was read says its units; on a clock past the split, the cells themselves and their own digests",
            v11 == hr11 == {"c": 100.0, "v": 1000.0, "n": 7.0} and v25 == hr25 == {"c": 50.0, "v": 2000.0, "n": 7.0} and np.array_equal(id25, own25) and not np.array_equal(id11, own11)
            and np.array_equal(id11, own11 + units_id([0.5])[0]) and held25 == last25.tobytes() and held11 == (last11 + units_id([0.5])[0]).tobytes(), str((v11, hr11, v25, hr25)))
        # A ROW IS READ UNDER A RECORD'S ID ALONE: a cube continued in place over a join still holds the row of the id the join absorbed (A@2024-03-05,
        # the old record's cells, 70) beside the record's own (A@2024-03-04, 80) - asked by the record's id, held_rows and the digest answer its row; asked by
        # the absorbed id, nothing is read: it is refused in words naming the record (world._own), never answered from the row a cube still holds under it
        import dataset_query as _dqo
        cells_o = np.array([[[80.0] * 4 + [1000.0, 80.0, 5.0]] * 2, [[70.0] * 4 + [900.0, 70.0, 4.0]] * 2])
        dg_o = _digests(cells_o, np.array([s0u, s1u]), FIELDS)
        mx_o = {"size": kept_size, "cube": cells_o, "row": {"A@2024-03-04": 0, "A@2024-03-05": 1}, "starts": np.array([s0u, s1u]), "ends": np.array([e0u, e1u]), "digests": dg_o}
        rec_o = {"t": "A@2024-03-04", "labels": [["A", "2024-03-04", "2024-03-05"]]}
        ds_o = {"matrix": mx_o, "recs": [rec_o], "by_t": {rec_o["t"]: rec_o}}
        hr_o = held_rows(ds_o, "A@2024-03-04", kept_size, None, None, (True, True, True))
        dt_o = _digest_through(ds_o, "A@2024-03-04", kept_size, None)
        said_o = []
        for read_o in (lambda: held_rows(ds_o, "A@2024-03-05", kept_size, None, None, (True, True, True)), lambda: _digest_through(ds_o, "A@2024-03-05", kept_size, None)):
            try:
                said_o.append(("read", read_o()))
            except _dqo.NoSuchSecurity as ex_o:
                said_o.append(str(ex_o))
        chk("A ROW IS READ UNDER A RECORD'S ID ALONE: the record's id reads its own row (80); the id a join absorbed reads nothing - never the row a continued cube still holds under it (70) - and is refused in words naming its record",
            hr_o is not None and list(hr_o[0]["c"]) == [80.0, 80.0] and dt_o is not None and dt_o[1] == np.asarray(dg_o[0, 1], dtype=np.uint64).tobytes()
            and said_o == ["A@2024-03-05 is now A@2024-03-04"] * 2, (None if hr_o is None else list(hr_o[0]["c"]), said_o))
        import candles as _cn                                                  # THE BUILD READS BY THE FACTS IT BUILDS (2026-10-16): a security the loaded world never knew
        seen, rows_was = [], _cn.rows
        peek6 = [lambda *a_: {"start": np.empty(0, dtype=np.int64)}]
        reading_was = (_cn.read_reading, _cn.reading, _cn.reading_moved)
        _cn.read_reading, _cn.reading, _cn.reading_moved = _rig_hand_reading(peek6)
        def _rows(sid, size, t0=None, t1=None, parts=None, pool=False, flow=False, progress=None, world=None):
            seen.append((sid, world is not None and sid in world["by_t"]))
            return {"start": np.empty(0, dtype=np.int64)}
        f_new = {"built": "2024-03-05T00:00:03", "through": "2024-03-04", "span": [int(ss[0]), int(slots[-1][1])], "coverage": {},
                 "securities": [{"t": t_, "holder": True, "stretches": [[t_.split("@")[0], int(ss[0]), int(slots[-1][1])]], "split_moments": [], "earn": [], "shares": 1e6, "life": [0, None]} for t_ in ("A", "NEW@2024-03-07")]}
        facts_path().write_text(json.dumps(f_new)); facts_file(f_new["built"]).write_text(json.dumps(f_new))
        _cn.rows = _rows
        try:
            build_matrix("1D", SET, log=lambda *_: None)
        finally:
            _cn.rows = rows_was
        chk("THE BUILD READS BY THE FACTS IT BUILDS: a security the loaded world never knew (listed since it was built) is read with the new facts' records - every security asked, each known to the records it was read by",
            [s_ for s_, _k in seen] == ["A", "NEW@2024-03-07"] and all(k_ for _s, k_ in seen), seen)
        # A CUBE IS CONTINUED IN PLACE (2026-11-04): laid whole once, then each thing that can move costs what moved
        import candle_store as _cs

        def facts_v(stamp, mutate):
            fv = json.loads(json.dumps(f_new)); fv["built"] = stamp; mutate(fv["securities"][0])
            facts_path().write_text(json.dumps(fv)); facts_file(stamp).write_text(json.dumps(fv))
        cells_now = {"A": {0: 10.0, 1: 11.0}, "NEW@2024-03-07": {1: 21.0}}     # the store as the hand reader answers it: name -> slot -> close
        asked6 = []

        def hand6(s_, size_, a_, b_, *x_, **k_):
            js = sorted(j_ for j_ in cells_now.get(s_, {}) if j_ < len(ss) and int(a_) <= int(ss[j_]) < int(b_))
            return dict({f_: np.array([cells_now[s_][j_] for j_ in js], dtype=np.float64) for f_ in FIELDS}, start=np.array([int(ss[j_]) for j_ in js], dtype=np.int64))

        def rows6(s_, size_, a_, b_, *x_, **k_):
            asked6.append((s_, int(a_)))
            return hand6(s_, size_, a_, b_)
        _cn.rows = rows6
        peek6[0] = hand6
        try:
            jz = matrix_json("1D", SET)
            j_before = fileio.read_json(jz)
            jz.write_text(json.dumps(dict(j_before, laid_from={"code": "an older builder"})))
            facts_v("2024-03-05T00:00:05", lambda s_: None)
            r2 = build_matrix("1D", SET, log=lambda *_: None)
            j2 = fileio.read_json(jz)

            def reads(j_):
                mx_ = load_matrix("1D", SET)
                n_, m_ = len(j_["ids"]), len(j_["starts"])
                return np.asarray(mx_["cube"])[:n_, :m_, FIELDS.index("c")].copy(), np.asarray(mx_["digests"])[:n_, :m_].copy(), np.asarray(mx_["cube"])[:n_, :m_].copy()

            def whole_true(j_):                                                 # the digests by the mix over the cells as they stand
                c_, d_, full_ = reads(j_)
                return c_, d_, full_, _digests(full_, np.array(j_["starts"], dtype=np.int64), FIELDS)
            c2, d2, full2, true2 = whole_true(j2)
            chk("THE BUILDER CHANGED: A NEW FILE, laid whole with room for names and slots, the old one swept; its digests what its cells say",
                r2.get("laid") == "the builder changed" and j2["file"] != j_before["file"] and j2["shape"][0] > len(j2["ids"]) and j2["shape"][1] > len(j2["starts"]) and j2["ids"] == ["A", "NEW@2024-03-07"] and np.array_equal(d2, true2), (r2, j2["file"], j_before["file"]))
            asked6.clear()
            facts_v("2024-03-05T00:00:06", lambda s_: s_.update(shares=2e6, name="renamed"))
            r1 = build_matrix("1D", SET, log=lambda *_: None)
            j1 = fileio.read_json(jz)
            chk("NEWER FACTS THAT MOVE NOTHING A CELL HOLDS (a share count, a name) only pair the cube with them: nothing read, the same cube file, the json naming the new facts",
                r1.get("paired") == j2["file"] and not asked6 and j1["file"] == j2["file"] and j1["facts_built"] == "2024-03-05T00:00:06" and j1["laid_from"] == {"code": _cube_code()}, (r1, asked6, j1.get("facts_built")))
            j0 = j1
            cells_now["A"][1] = 11.5
            facts_v("2024-03-05T00:00:07", lambda s_: s_.update(split_moments=[[int(ss[1]), 3.0]]))
            asked6.clear()
            r4 = build_matrix("1D", SET, log=lambda *_: None)
            j4a = fileio.read_json(jz)
            c4, d4, full4, true4 = whole_true(j4a)
            chk("A SPLIT ON ONE NAME: ITS ROW LAID AGAIN, in place, from its first candle; the same file; no other name read; its digests what its new cells say",
                r4.get("again") == 1 and j4a["file"] == j2["file"] and [x_[0] for x_ in asked6] == ["A"] and asked6[0][1] == int(ss[0]) and np.array_equal(d4, true4) and c4[0, 1] == 11.5 and (d4[0, 0] == d2[0, 0]).all() and (d4[0, 1] != d2[0, 1]).all() and np.array_equal(d4[1], d2[1]), (r4, asked6))
            cells_now["NEW@2024-03-07"][1] = 22.5
            facts_v("2024-03-05T00:00:08", lambda s_: s_.update(split_moments=[[int(ss[1]), 3.0]]))
            asked6.clear()
            r5 = build_matrix("1D", SET, log=lambda *_: None)
            j5 = fileio.read_json(jz)
            c5, d5, full5, true5 = whole_true(j5)
            row_new = j5["ids"].index("NEW@2024-03-07")
            chk("A SESSION THE STORE REWROTE, NO NOTE TOLD: the row whose reading of it differs from what the store answers now read again from that session's slot, no other; the digests moved for it alone",
                r5.get("moved") == 1 and asked6 == [("NEW@2024-03-07", int(ss[1]))] and np.array_equal(d5, true5) and c5[row_new, 1] == 22.5 and np.array_equal(d5[0], d4[0]) and (d5[row_new, -1] != d4[row_new, -1]).all(), (r5, asked6))
            asked6.clear()
            r6 = build_matrix("1D", SET, log=lambda *_: None)
            chk("...asked again with nothing moved: nothing read, nothing laid", r6.get("paired") == j5["file"] and not asked6, r6)
            cells_now["A"][1], cells_now["NEW@2024-03-07"][1] = 11.75, 23.25
            facts_v("2024-03-05T00:00:08b", lambda s_: s_.update(split_moments=[[int(ss[1]), 3.0]]))
            asked6.clear()
            r_m = build_matrix("1D", SET, log=lambda *_: None)
            j_m = fileio.read_json(jz)
            c_m, d_m, full_m, true_m = whole_true(j_m)
            chk("ONE SESSION REWRITTEN FOR EVERY NAME: every row whose reading of it moved read again from that session's slot and none before it, in place; the cells and digests what the store says now; the digests before it stand",
                r_m.get("moved") == 2 and sorted(asked6) == [("A", int(ss[1])), ("NEW@2024-03-07", int(ss[1]))] and j_m["file"] == j5["file"] and np.array_equal(d_m, true_m) and c_m[0, 1] == 11.75 and c_m[row_new, 1] == 23.25
                and np.array_equal(d_m[:, 0], d5[:, 0]) and (d_m[0, 1] != d5[0, 1]).all(), (r_m, asked6))
            cells_now["A"].pop(1)
            facts_v("2024-03-05T00:00:08c", lambda s_: s_.update(split_moments=[[int(ss[1]), 3.0]]))
            build_matrix("1D", SET, log=lambda *_: None)
            j_t = fileio.read_json(jz)
            took_away = j_t["last"][0] == 0 and j_t["first"][0] == 0 and np.array_equal(whole_true(j_t)[1], whole_true(j_t)[3])
            cells_now["A"][1] = 11.75
            facts_v("2024-03-05T00:00:08d", lambda s_: s_.update(split_moments=[[int(ss[1]), 3.0]]))
            build_matrix("1D", SET, log=lambda *_: None)
            j_b = fileio.read_json(jz)
            d5 = whole_true(j_b)[1]
            chk("...A REVISION THAT TOOK A CANDLE AWAY: the row's last slot goes back to the last it holds, and comes on again when the candle returns", took_away and j_b["last"][0] == 1, (j_t["last"], j_b["last"]))
            cells_now["A"][len(ss)] = 13.0                                   # a candle the store holds after the cube's last slot
            facts_v("2024-03-05T00:00:08e", lambda s_: s_.update(split_moments=[[int(ss[1]), 3.0]]))
            asked6.clear()
            r_l = build_matrix("1D", SET, log=lambda *_: None)
            chk("...a candle the store holds after the cube's last slot moves no row: it comes with its slot", r_l.get("paired") == j5["file"] and not asked6, (r_l, asked6))
            # a session lands and a name joins: the facts' span one slot on
            span_end_was = int(slots[-1][1])
            more_slots = XT.slots(XT.Calendar.xnys(), int(ss[0]), span_end_was + 5 * 86_400 * 10 ** 9, "1D", EVERY_PART)
            new_j = len(j5["starts"])
            ss_more = np.array([s_ for s_, _e in more_slots], dtype=np.int64)
            ss_was = ss
            ss = ss_more
            cells_now["A"][new_j] = 13.0
            cells_now["JOIN@2024-03-08"] = {new_j: 31.0}
            fv7 = json.loads(json.dumps(f_new))
            fv7["built"] = "2024-03-05T00:00:09"
            fv7["span"] = [int(ss[0]), int(more_slots[new_j][1])]
            fv7["securities"][0]["split_moments"] = [[int(ss[1]), 3.0]]
            fv7["securities"].append({"t": "JOIN@2024-03-08", "holder": True, "stretches": [["JOIN", int(ss[new_j]), int(more_slots[new_j][1])]], "split_moments": [], "earn": [], "shares": 1e6, "life": [0, None]})
            facts_path().write_text(json.dumps(fv7)); facts_file(fv7["built"]).write_text(json.dumps(fv7))
            held_map = load_matrix("1D", SET)
            held_c = np.asarray(held_map["cube"])[:len(j5["ids"]), :len(j5["starts"])].copy()
            asked6.clear()
            r7 = build_matrix("1D", SET, log=lambda *_: None)
            j7 = fileio.read_json(jz)
            c7, d7, full7, true7 = whole_true(j7)
            asks7 = {x_[0]: x_[1] for x_ in asked6}
            row_a, row_j = j7["ids"].index("A"), j7["ids"].index("JOIN@2024-03-08")
            chk("A SESSION LANDS: CONTINUED IN PLACE, the same file; each row read only from the new slot; the slot's cells and digests what a whole lay's are; the prefix of every digest unchanged; a name new to the facts takes a free row, read whole; the row's last slot moved on",
                r7.get("continued") == len(j5["ids"]) and r7.get("joined") == 1 and j7["file"] == j5["file"] and asks7["A"] == int(ss[new_j]) and asks7["JOIN@2024-03-08"] == int(ss[0]) and np.array_equal(d7, true7) and np.array_equal(d7[:len(j5["ids"]), :new_j], d5)
                and c7[row_a, new_j] == 13.0 and c7[row_j, new_j] == 31.0 and j7["last"][row_a] == new_j and j7["first"][row_j] == new_j and j7["last"][row_j] == new_j, (r7, asks7))
            chk("...A READER HOLDING THE OLD MAP reads the slots its json listed, unchanged", np.array_equal(np.asarray(held_map["cube"])[:len(j5["ids"]), :len(j5["starts"])], held_c, equal_nan=True))
            del held_map
            # THE SLOTS END WHERE THE RECORDS REACH (2026-11-07): the records' reach steps back a slot, then moves on
            reads_was, g["_reads"] = g["_reads"], lambda root=None: {}                 # what the facts are built from stands still here: the matrix alone is judged (before the code is named: _reads is part of it)
            fv7["code"] = _facts_code()
            facts_path().write_text(json.dumps(fv7)); facts_file(fv7["built"]).write_text(json.dumps(fv7))
            fileio.write_json(reads_path(), {"facts": fv7["built"], "read": {}})
            reach_was = _cn.reached_through
            reach_to = [int(more_slots[new_j - 1][1])]
            got8 = {}
            try:
                _cn.reached_through = lambda size_, sids_, ds_=None, parts_=EVERY_PART, look=None: reach_to[0]
                got8["stale_back"] = stale()
                asked6.clear()
                got8["back"] = build_matrix("1D", SET, log=lambda *_: None)
                got8["asked_back"] = list(asked6)
                j8 = fileio.read_json(jz)
                reach_to[0] = int(more_slots[new_j][1])
                got8["stale_on"] = stale()
                asked6.clear()
                got8["on"] = build_matrix("1D", SET, log=lambda *_: None)
                asks9 = {x_[0]: x_[1] for x_ in asked6}
                j9 = fileio.read_json(jz)
                c9 = whole_true(j9)[0]
                got8["stale_now"] = stale()
                # A WRITER STOPPED AFTER ITS JSON, BEFORE ITS END: the matrix current, its mark open - the look that skips a current matrix sees it, and the next laying ends it
                dead_ = _Restating(_world_matrix())                             # the matrix stale() judges
                dead_.began()
                dead_.let_go()                                                  # as a killed process lets its lock go: its began never ended
                got8["stale_stopped"] = (stale(), restated()[1])
                got8["relaid"] = build(log=lambda *_: None)                    # the caller that skips a current matrix: its look, then its laying
                got8["stale_after"] = (stale(), restated()[1])
                # A STOPPED MARK IS ENDED BY ITS WRITER'S NEXT LAYING EVEN WHEN THAT ONE RESTATES NOTHING (a cube laid from nothing, a pass with nothing to read again)
                dead_ = _Restating(cube_json(CUT[0]))
                dead_.began()
                dead_.let_go()
                cube_json(CUT[0]).parent.mkdir(parents=True, exist_ok=True)
                had_json = cube_json(CUT[0]).exists()
                if not had_json:
                    cube_json(CUT[0]).write_text("{}")
                got8["cube_stopped"] = restated()[1]
                with restating(cube_json(CUT[0])):
                    pass
                got8["cube_after"] = restated()[1]
                # A SECOND LAYING THAT RESTATES WHILE A DEAD ONE'S MARK IS OPEN: both marks name the writer's one lock, which the second holds -
                # under way while it lays, and its end ends the dead one's mark too; the lock's file stands after (where the next laying meets)
                dead_ = _Restating(cube_json(CUT[0]))
                dead_.began()
                dead_.let_go()
                with restating(cube_json(CUT[0])) as R2_:
                    R2_.began()
                    got8["second_during"] = (restated()[1], fileio.held(location() / R2_.lock))
                got8["second_after"] = (restated()[1], (location() / R2_.lock).exists(), fileio.held(location() / R2_.lock))
                if not had_json:
                    cube_json(CUT[0]).unlink()
            finally:
                g["_reads"] = reads_was
                _cn.reached_through = reach_was
            moved_ = ("matrix", "its records reach moved from its last candle")
            chk("THE SLOTS END WHERE THE RECORDS REACH (2026-11-07): the reach steps back a slot -> stale, the same file, its json listing the slots before it, A's candles "
                "ending at its last cell before it, JOIN - whose one candle lay there - holding none, nothing read; the reach moves on -> stale, the slot laid again from there (A and JOIN read "
                "from it, their cells and windows as before); then current",
                got8["stale_back"] == moved_ and got8["back"].get("stepped_back") == 2 and got8["asked_back"] == [] and j8["file"] == j7["file"] and len(j8["starts"]) == new_j
                and j8["starts"] == j7["starts"][:new_j] and j8["last"][row_a] == max(j_ for j_ in cells_now["A"] if j_ < new_j) and (j8["first"][row_j], j8["last"][row_j]) == (-1, -1)
                and got8["stale_on"] == moved_ and j9["file"] == j7["file"] and len(j9["starts"]) == new_j + 1 and asks9.get("A") == int(ss[new_j]) and asks9.get("JOIN@2024-03-08") == int(ss[new_j])
                and c9[row_a, new_j] == 13.0 and c9[row_j, new_j] == 31.0 and j9["last"][row_a] == new_j and (j9["first"][row_j], j9["last"][row_j]) == (new_j, new_j) and got8["stale_now"] is None,
                (got8, asks9, len(j8["starts"]), j8["last"][row_a], (j8["first"][row_j], j8["last"][row_j]), new_j))
            chk("A LAYING STOPPED AFTER ITS JSON AND BEFORE ITS END IS SEEN BY THE LOOK THAT SKIPS A CURRENT MATRIX (stale: 'a laying that restated it stopped'); the build it asks ends the mark, then current and nothing under way",
                got8["stale_stopped"][0] is not None and "stopped" in got8["stale_stopped"][0][1] and got8["stale_stopped"][1] and got8["stale_after"] == (None, False), {k_: got8[k_] for k_ in ("stale_stopped", "stale_after")})
            chk("...A STOPPED MARK IS ENDED BY ITS WRITER'S NEXT LAYING EVEN WHEN THAT ONE RESTATES NOTHING: under way, then a laying of the same cube that never began, then not",
                got8["cube_stopped"] and not got8["cube_after"], (got8["cube_stopped"], got8["cube_after"]))
            chk("...A SECOND LAYING THAT RESTATES WHILE A DEAD ONE'S MARK IS OPEN holds the writer's one lock: under way while it lays, and its end ends both marks; the lock's file stands, held by nobody",
                got8["second_during"] == (True, True) and got8["second_after"] == (False, True, False), (got8["second_during"], got8["second_after"]))
            ss = ss_was
        finally:
            _cn.rows = rows_was
            _cn.read_reading, _cn.reading, _cn.reading_moved = reading_was
        j4 = fileio.read_json(matrix_json("1D", SET))
        mx3 = load_matrix("1D", SET)
        n3, m3 = len(mx3["ids"]), len(mx3["starts"])
        whole3 = _digests(np.asarray(mx3["cube"])[:n3, :m3], mx3["starts"], FIELDS)
        chk("A BUILD LAYS ITS DIGESTS BESIDE ITS CELLS: the json's cube has its .cells, mapped as the matrix loads, every digest what its cells say, the names told apart; a build pairing newer facts lays neither",
            n3 >= 2 and mx3["cube"].shape[0] > n3 and mx3["cube"].shape[1] > m3 and mx3["digests"] is not None and np.array_equal(np.asarray(mx3["digests"])[:n3, :m3], whole3) and (whole3[0, -1] != whole3[1, -1]).all()
            and (td / "1-day" / j4["file"]).with_suffix(".cells").exists() and j1["file"] == j0["file"], sorted(p_.name for p_ in (td / "1-day").iterdir()))
        other_ = td / "1-day" / "@world~20200103T000000.bin"
        other_.write_bytes((td / "1-day" / j4["file"]).read_bytes())
        (td / "1-day" / "@world~20200103T000000.cells").write_bytes((td / "1-day" / j4["file"]).with_suffix(".cells").read_bytes())
        chk("...A DIGEST FILE CARRIES THE LAY IT WAS LAID WITH: its head names its cube's file, so beside another lay's cube, whatever its name, it is no digest file; a torn or empty one neither; none: a reader hashes what it reads",
            _digest_map(other_, j4["shape"]) is None and _digest_map(td / "1-day" / j4["file"], j4["shape"]) is not None and _digest_map(td / "1-day" / "@world~nothing.bin", j4["shape"]) is None)
        (td / "1-day" / "@world~20200103T000000.cells").write_bytes(b"")
        chk("...a torn head reads as none", _digest_map(other_, j4["shape"]) is None)
        other_.unlink()
        (td / "1-day" / "@world~20200103T000000.cells").unlink()
        del mx3
        for old_ in ("@world~20200101T000000.bin", "@world~20200101T000000.cells", "@world~20200102T000000.cells"):   # as a build names them: '@world~1.bin' would be the short-name alias of a file already here, and open it
            (td / "1-day" / old_).write_bytes(b"0")
        (td / "1-day" / "@world.lock").write_bytes(b"")
        swept = sweep_cubes(matrix_json("1D", SET))
        stands = {p_.name for p_ in (td / "1-day").iterdir()}
        chk("...A CUBE AND ITS DIGESTS ARE SWEPT TOGETHER: a cube the json no longer names goes with its .cells, a .cells whose cube has gone too; the named pair, the json and the lock stay",
            {"@world~20200101T000000.bin", "@world~20200101T000000.cells", "@world~20200102T000000.cells"} <= set(swept) and j4["file"] in stands and Path(j4["file"]).with_suffix(".cells").name in stands and "@world.json" in stands and "@world.lock" in stands, (swept, stands))
    finally:
        g["WORLD"] = world_was
        _cn_r.reached_through = reach_real

    def copy_with(edit):                                                       # this file, edited, as a module of its own: what its code hashes read
        import importlib.util
        import scratch
        src_ = HERE.read_text(encoding="utf-8")
        edited = edit(src_)
        if edited == src_:
            raise AssertionError("the edit changed nothing")
        with scratch.block() as d_:
            p_ = Path(d_) / "world_edited.py"
            p_.write_text(edited, encoding="utf-8")
            spec_ = importlib.util.spec_from_file_location("world_edited", p_)
            mod_ = importlib.util.module_from_spec(spec_)
            spec_.loader.exec_module(mod_)
            return mod_._cube_code(), mod_._facts_code()
    # A FACT CACHE'S MOVE RESTATES ITS NAMES ALONE (2026-11-04)
    import candle_store as _cs5
    import dataset_meta as _dm5
    import scratch
    td5 = Path(scratch.folder(prefix="orchard-world-restate-"))
    import identity as _idn5
    ident5, _idn5.IDENT = _idn5.IDENT, td5 / "ident"
    was5 = (globals()["WORLD"], paths.EARN, paths.QUARTERS, paths.REF, reference.record, _dm5._eps_ttm, _dm5.company_shares, globals()["build_facts"], globals()["_earn_moments"])
    said5 = {"A": {"name": "A co", "type": "CS", "active": True, "weighted_shares": 1e6}, "B": {"name": "B co", "type": "CS", "active": True, "weighted_shares": 2e6}}
    read5 = []
    globals()["WORLD"], paths.EARN, paths.QUARTERS, paths.REF = td5, td5 / "earn", td5 / "quarters", td5 / "ref"
    for d5 in (paths.EARN, paths.QUARTERS, paths.REF):
        d5.mkdir()
        for t5 in "AB":
            (d5 / (t5 + ".json")).write_text("{}", encoding="utf-8")
            os.utime(d5 / (t5 + ".json"), (1000.0, 1000.0))
    reference.record = lambda t5, since=None: (read5.append(t5), said5.get(t5))[1]
    _dm5._eps_ttm = lambda t5: {"A": 1.0, "B": 2.0}[t5]
    _dm5.company_shares = lambda w5, c5: w5
    globals()["_earn_moments"] = lambda t5, c5: []
    full5 = []
    globals()["build_facts"] = lambda **k5: full5.append(k5) or {"built": "the whole build"}
    rec5 = lambda t5, sh5: {"t": t5, "holder": True, "name": t5 + " co", "type": "CS", "sic": None, "cik": None, "gics": None, "kind": "stock", "shares": sh5, "class_shares": None, "sec": None,
                            "stretches": [[t5, 0, 10]], "split_moments": [], "sp": [], "eps": {"A": 1.0, "B": 2.0}[t5], "earn": [], "life": [0, None]}
    gone5 = {"t": "C", "holder": False, "name": "A co", "type": "CS", "sic": None, "cik": None, "gics": None, "kind": "stock", "shares": 5.0, "class_shares": None, "sec": None, "stretches": [["A", 0, 3]], "split_moments": [], "sp": [], "eps": None, "earn": [], "life": [0, 3]}
    f5 = {"built": "2024-01-01T00:00:00", "code": _facts_code(), "through": "x", "span": [0, 10], "coverage": {"missing_ref": 0, "splits_rejected": []}, "securities": [rec5("A", 1e6), rec5("B", 2e6), gone5]}
    try:
        store5 = (globals()["_sessions_held"], _cs5.market_restated)
        globals()["_sessions_held"], _cs5.market_restated = (lambda root=None: {}), (lambda *a, **k: {})   # no store in this rig: its sessions are _built_from_selftest's
        f5 = _write_facts(f5, _reads())
        members_was5, corrections_was5 = paths.INDEX_LIST, paths.CORRECTIONS
        try:
            paths.INDEX_LIST, paths.CORRECTIONS = td5 / "members", td5 / "no corrections"
            import sp500_universe as spu5
            succ_was5 = spu5.SUCCESSIONS
            spu5.SUCCESSIONS = td5 / "no successions"
            paths.INDEX_LIST.mkdir()
            (paths.INDEX_LIST / "members~1.json").write_text("{}", encoding="utf-8")
            os.utime(paths.INDEX_LIST / "members~1.json", (4000.0, 4000.0))
            _write_facts(f5, _reads())
            listed_before = stale()
            os.utime(paths.INDEX_LIST / "members~1.json", (3000.0, 3000.0))       # another version, older by its time: no time is compared with another file's
            listed_after = stale()
        finally:
            paths.INDEX_LIST, paths.CORRECTIONS = members_was5, corrections_was5
            spu5.SUCCESSIONS = succ_was5
        chk("THE INDEX'S LIST MOVED, a new reply of the public tables: the facts are stale by that reason (a set's rows are what they read), whatever its time; the version they were built from is no reason",
            listed_after == ("facts", "the index's list moved") and listed_before is not None and listed_before[0] == "matrix", (listed_before, listed_after))
        _write_facts(f5, _reads())
        (paths.REF / "NEW.json").write_text("{}", encoding="utf-8")
        young5 = (_reads()["the reference statements"]["NEW.json"], stale())
        _write_facts(f5, _reads())                                                 # as who read it while it was young names it
        os.utime(paths.REF / "NEW.json", (1000.0, 1000.0))
        settled5 = (_reads()["the reference statements"]["NEW.json"], stale())
        os.utime(paths.REF / "NEW.json")
        waited5 = _reads(settled=True)["the reference statements"]["NEW.json"]
        owed_new5 = ("facts", "the reference statements of 1 name moved (NEW)")
        chk("A FILE WRITTEN WITHIN THE DISK'S TICK IS OWED AT ONCE, under a word that is not the one it settles to: who read it while it was young is owed a look again, and a build lets the tick pass before it reads",
            young5[0][2:] == [factstore.YOUNG] and young5[1] == owed_new5 and len(settled5[0]) == 2 and settled5[1] == owed_new5 and len(waited5) == 2, (young5, settled5, waited5))
        (paths.REF / "NEW.json").unlink()
        _write_facts(f5, _reads())
        write5, stops5 = fileio.write_json, []
        other5 = dict(f5, securities=[dict(f5["securities"][0], shares=7e6)] + f5["securities"][1:])
        for k5 in range(4):
            left5 = [k5]

            def stopping(path, x, **k):
                if not left5[0]:
                    raise KeyboardInterrupt
                left5[0] -= 1
                return write5(path, x, **k)
            fileio.write_json = stopping
            try:
                _write_facts(other5, _reads())
            except KeyboardInterrupt:
                pass
            finally:
                fileio.write_json = write5
            stops5.append((load_facts()["securities"] == other5["securities"], _facts_owed()))
            f5 = _write_facts(f5, _reads())
        unknown5 = ("facts", "what they were built from is not known")
        chk("FACTS BESIDE WHAT OTHER FACTS WERE BUILT FROM ARE NOT KNOWN, AND BUILT AGAIN: a build stopped after each of its writes leaves the old facts with what they were built from, or the new ones judged not known, never the new ones by the old ones' reading",
            stops5 == [(False, None), (False, None), (True, unknown5), (True, None)], stops5)
        none_moved = restate(lambda *_: None)
        built0 = load_facts()["built"]
        os.utime(paths.REF / "A.json", (900.0, 900.0))
        moved5 = stale()
        said5["A"]["weighted_shares"] = 3e6
        read5.clear()
        n5 = restate(lambda *_: None)
        f6 = load_facts()
        chk("A FACT CACHE'S MOVE RESTATES ITS NAMES ALONE: nothing moved, nothing written; one company's statement moved: its record alone says so, a security that no longer holds that ticker and the other names as they were, a new stamp and its file, no whole build",
            none_moved == 0 and built0 == f5["built"] and n5 == 1 and read5 == ["A"] and f6["securities"][0]["shares"] == 3e6 and f6["securities"][1] == f5["securities"][1] and f6["securities"][2] == gone5
            and f6["built"] != f5["built"] and facts_file(f6["built"]).exists() and f6["coverage"]["shares"] == 3 and not full5 and moved5 == ("facts", "the reference statements of 1 name moved (A)"), (none_moved, n5, read5, f6["securities"][0]["shares"], moved5))
        os.utime(paths.EARN / "A.json", (7000.0, 7000.0))
        built1 = load_facts()["built"]
        wrote1, owed5 = fileio.stat(facts_path()).st_mtime_ns, stale()
        same5 = restate(lambda *_: None)
        chk("...A STATEMENT THAT CAME BACK THE SAME moves no version and writes no facts: it is named as read, and owes nothing again", same5 == 0 and load_facts()["built"] == built1 and fileio.stat(facts_path()).st_mtime_ns == wrote1
            and owed5[0] == "facts" and _moved(load_facts(), _reads()) == {}, (same5, owed5))
        os.utime(paths.REF / "B.json", (7000.0, 7000.0))
        said5["B"]["active"] = False
        ended5 = restate(lambda *_: None)
        chk("...A LISTING THAT ENDED says so and the whole build reads its last session from the store", ended5 is None)
        said5["B"]["active"] = True
        owed_was5 = (globals()["_facts_owed"], globals()["_matrix_owed"])
        os.utime(paths.REF / "B.json", (7100.0, 7100.0))
        seq5 = [("facts", "the rig's"), None]
        globals()["_facts_owed"], globals()["_matrix_owed"] = (lambda root=None: seq5.pop(0) if seq5 else None), (lambda: None)
        try:
            r5 = build(log=lambda *_: None)
        finally:
            globals()["_facts_owed"], globals()["_matrix_owed"] = owed_was5
        chk("...THE BUILD RESTATES INSTEAD OF BUILDING: no whole build, the one lock taken and let go, what it restated said", not full5 and "restated" in r5 and "built_facts" not in r5 and (td5 / "build.lock").exists(), r5)
        asked5 = []

        def moving_record(t5, since=None):
            asked5.append(t5)
            os.utime(paths.REF / "B.json", (8000.0, 8000.0))                           # a statement lands while the facts are being stated
            return said5.get(t5)
        reference.record = moving_record
        said5["A"]["weighted_shares"] = 9e6
        os.utime(paths.REF / "A.json", (7200.0, 7200.0))
        restate(lambda *_: None)
        chk("...A CACHE THAT MOVES WHILE THE FACTS ARE STATED IS NOT LOST: the facts name what stood before they read, so it is owed still", stale() == ("facts", "the reference statements of 1 name moved (B)") and bool(asked5), (stale(), asked5))
    finally:
        globals()["_sessions_held"], _cs5.market_restated = store5
        _idn5.IDENT = ident5
        globals()["WORLD"], paths.EARN, paths.QUARTERS, paths.REF, reference.record, _dm5._eps_ttm, _dm5.company_shares, globals()["build_facts"], globals()["_earn_moments"] = was5
    st_d = np.array([100, 200, 300, 400, 500, 600], dtype=np.int64)
    cells_d = np.arange(3 * 6 * len(FIELDS), dtype=np.float64).reshape(3, 6, len(FIELDS)) + 0.5
    cells_d[2, 1:3, :] = np.nan
    D0 = _digests(cells_d, st_d, FIELDS)

    def moved(fn, starts=st_d):
        c_ = cells_d.copy()
        fn(c_)
        return _digests(c_, starts, FIELDS)
    one = moved(lambda c_: c_.__setitem__((1, 3, 2), c_[1, 3, 2] + 1e-9))
    chk("THE CELLS' DIGESTS: one number moved in one candle moves that name's digest from that slot on, never before it, never another name's",
        np.array_equal(one[1, :3], D0[1, :3]) and (one[1, 3:] != D0[1, 3:]).all(axis=1).all() and np.array_equal(one[[0, 2]], D0[[0, 2]]))

    def swap_slots(c_):
        c_[0, 1, 3], c_[0, 2, 3] = float(c_[0, 2, 3]), float(c_[0, 1, 3])

    def swap_fields(c_):
        c_[0, 4, 0], c_[0, 4, 1] = float(c_[0, 4, 1]), float(c_[0, 4, 0])
    a_nan = np.frombuffer((0x7FF8000000000001).to_bytes(8, "little"), dtype=np.float64)[0]
    chk("...two candles' numbers swapped, two fields' numbers swapped and the same numbers on other moments all read as different; every NaN reads as one; a sign of zero is a different number",
        (moved(swap_slots)[0, 2:] != D0[0, 2:]).all() and (moved(swap_fields)[0, 4:] != D0[0, 4:]).all() and (moved(lambda c_: None, st_d + 1)[0] != D0[0]).all()
        and np.array_equal(moved(lambda c_: c_.__setitem__((2, 1, 0), a_nan)), D0) and (moved(lambda c_: c_.__setitem__((0, 0, 0), -0.0))[0, 0] != _digests(np.where(cells_d == cells_d[0, 0, 0], 0.0, cells_d), st_d, FIELDS)[0, 0]).any())
    cont = _digests(cells_d[:, :4], st_d[:4], FIELDS)
    rest = _digests(cells_d[:, 4:], st_d[4:], FIELDS) + cont[:, -1:, :]
    chk("...a block continues a row by adding what it continues from: laid in two pieces equals laid whole, and the difference of two digests is the stretch between them alone, by itself",
        np.array_equal(np.concatenate([cont, rest], axis=1), D0) and np.array_equal(D0[:, 4] - D0[:, 1], _digests(cells_d[:, 2:5], st_d[2:5], FIELDS)[:, -1]))
    cell_b = 8 * len(FIELDS)
    by_piece = {p_: _digests(cells_d, st_d, FIELDS, piece=p_) for p_ in (1, 2 * cell_b, 4 * cell_b, 6 * cell_b, 13 * cell_b, 10 ** 9)}
    chk("...HASHED IN PIECES: a slot, a part of a row, a part over a row's end, one row, two rows and more than the block, each equal to the block hashed in one piece, bit for bit",
        all(np.array_equal(d_, by_piece[10 ** 9]) for d_ in by_piece.values()) and np.array_equal(by_piece[10 ** 9], D0), [p_ for p_, d_ in by_piece.items() if not np.array_equal(d_, D0)])
    mem_d = np.ones((3, 6), dtype=bool)
    keep_d = np.arange(6)
    hashed = Matrix("rig", 0.0, "1D", EVERY_PART, 100, 700, ["A", "B", "C"], st_d, st_d + 100, FIELDS, cells_d, None, 0, mem_d, keep_d, False)
    mapped = Matrix("rig", 0.0, "1D", EVERY_PART, 100, 700, ["A", "B", "C"], st_d, st_d + 100, FIELDS, cells_d, np.arange(3), 0, mem_d, keep_d, True, digests=D0)
    inside = Matrix("rig", 0.0, "1D", EVERY_PART, 200, 700, ["C", "A"], st_d[1:], st_d[1:] + 100, FIELDS, cells_d, np.array([2, 0]), 1, mem_d[[2, 0]][:, 1:], keep_d[1:], True, digests=D0)
    inside_h = Matrix("rig", 0.0, "1D", EVERY_PART, 200, 700, ["C", "A"], st_d[1:], st_d[1:] + 100, FIELDS, cells_d, np.array([2, 0]), 1, mem_d[[2, 0]][:, 1:], keep_d[1:], False)
    some = Matrix("rig", 0.0, "1D", EVERY_PART, 200, 700, ["B"], st_d[[1, 3, 5]], st_d[[1, 3, 5]] + 100, FIELDS, cells_d, np.array([1]), 0, mem_d[[1]][:, [1, 3, 5]], keep_d[[1, 3, 5]], True, cols=np.array([1, 3, 5]), digests=D0)
    ids = cells_id(mapped, 4)
    chk("world.cells_id: the digests read and the cells hashed agree at every slot, over a whole matrix and one that begins inside the cube (its first candle is its identity's first); 16 bytes a name; nothing read is nothing; past the end is the end",
        all(np.array_equal(read_ids(mapped, k), read_ids(hashed, k)) for k in range(1, 7)) and all(np.array_equal(read_ids(inside, k), read_ids(inside_h, k)) for k in range(1, 6))
        and set(ids) == {"A", "B", "C"} and all(len(v) == 16 for v in ids.values()) and ids == cells_id(hashed, 4) and not read_ids(mapped, 0).any() and np.array_equal(read_ids(mapped, 99), read_ids(mapped, 6)))
    piece_was = DIGEST_PIECE
    try:
        globals()["DIGEST_PIECE"] = 2 * 8 * len(FIELDS) * 3                           # two slots of the three names a piece: a matrix's own cells read in pieces of slots
        fresh = hashed.take(np.arange(3))                                              # the same cells, nothing hashed yet
        chk("...a matrix's own cells hashed a piece of slots at a time read what its digests read, through every slot",
            all(np.array_equal(read_ids(fresh, k), D0[:, k - 1]) for k in range(1, 7)))
        none_ = hashed.take(np.arange(0))                                              # a matrix of no names: its read is empty, never a piece of no width
        chk("...a matrix of no names reads nothing at every slot", all(read_ids(none_, k).shape == (0, 2) for k in range(0, 7)) and cells_id(none_, 6) == {})
    finally:
        globals()["DIGEST_PIECE"] = piece_was
    import dataset_query as _dq3
    member_root = Path(scratch.folder(prefix="orchard-world-members-"))
    kept_was, made_was = paths.KEPT, _members_made
    made_n = []
    g2 = globals()

    def counted_made(ds_, kind_, floor_):
        made_n.append(kind_)
        return made_was(ds_, kind_, floor_)
    st_m = np.array([100, 200, 300, 400], dtype=np.int64)

    def world_m(sp_a=350, file_="@world~1.bin", dg_=None):
        mx_ = {"starts": st_m, "ends": st_m + 100, "file": file_, "digests": dg_}
        recs_ = [{"t": "A", "row": 0, "first": 0, "last": 3, "sp": [[100, sp_a]], "holder": True, "label": "A", "kind": "stock", "type": "CS"},
                 {"t": "B", "row": 1, "first": 1, "last": 2, "sp": [[200, 500]], "holder": True, "label": "B", "kind": "stock", "type": "CS"}]
        return {"matrix": mx_, "recs": recs_, "mtime": ("rig", id(mx_))}
    paths.KEPT, g2["_members_made"] = member_root, counted_made
    held_m = None
    try:
        m1 = members_of(world_m(), "sp500", 50e6)
        m2 = members_of(world_m(), "sp500", 50e6)
        files1 = sorted(p_.name for p_ in (member_root / "members").iterdir())
        writable = True
        try:
            m1[0, 0] = False
        except ValueError:
            writable = False
        chk("A SET'S MEMBERSHIP IS ONE FILE ON THE MACHINE: worked out once by the one rule (A in the set for the slots its stretch holds, B from its own window), mapped read only; another world with the same inputs reads the same file, nothing worked out again",
            np.asarray(m1).tolist() == [[True, True, True, False], [False, True, True, False]] and len(made_n) == 1 and np.array_equal(m1, m2) and len(files1) == 1 and isinstance(m1, np.memmap) and not writable, (np.asarray(m1).tolist(), made_n, files1))
        m3 = members_of(world_m(sp_a=250), "sp500", 50e6)
        files3 = sorted(p_.name for p_ in (member_root / "members").iterdir())
        chk("...WHAT IT READ MOVED (a stretch of the index): a new file beside the old, the holder of the old map still reading its own",
            len(made_n) == 2 and np.asarray(m3).tolist() == [[True, True, False, False], [False, True, True, False]] and np.asarray(m1).tolist()[0] == [True, True, True, False] and len(files3) == 2, (made_n, files3))
        members_of(world_m(file_="@world~2.bin"), "sp500", 50e6)
        members_of(world_m(), "sp500macro", 50e6)
        chk("...another cube's cells and another set are other files: nothing is shared by accident", len(made_n) == 4, made_n)
        hand_m = world_m()
        del hand_m["matrix"]["file"]
        members_of(hand_m, "sp500", 50e6)
        chk("...a hand world with no cube file works it out and keeps it in its own memory: no file", len(made_n) == 5, made_n)
        dg_m = np.arange(16, dtype=np.uint64).reshape(2, 4, 2)
        members_of(world_m(dg_=dg_m), "sp500", 50e6)
        members_of(world_m(dg_=dg_m.copy()), "sp500", 50e6)
        n_same = len(made_n)
        dg_moved = dg_m.copy()
        dg_moved[1, 3, 0] += np.uint64(1)
        members_of(world_m(dg_=dg_moved), "sp500", 50e6)
        chk("...A ROW LAID AGAIN IN PLACE, THE SAME FILE'S NAME: its digests moved, so what the membership read moved (the dollar-volume floor reads the cells): a new file; the same digests the same file", n_same == 6 and len(made_n) == 7, made_n)
        # THE MEMBERSHIP IS KEYED BY THE UNITS AT NOW: B splits 0.5 at 250 (the rig's own Units over its records); the clock at 200, then 300, in one process
        files_m = lambda: {p_.name for p_ in (member_root / "members").iterdir()}
        _PENDING["rig-members"] = [(250, "B", 0.5)]
        now_m = XT.now_ns
        try:
            name_plain = Path(members_of(world_m(), "sp500", 50e6).filename).name       # the same world with no units: the cells' own identity
            f0_m, n0_m = files_m(), len(made_n)
            XT.now_ns = lambda: 200
            w_u = world_m()
            w_u["matrix"]["units"] = Units(["A", "B"], "rig-members")
            name_at = Path(members_of(w_u, "sp500", 50e6).filename).name
            f_at, keys_at, n_at = files_m() - f0_m, set(_dq3._cache(w_u, "membership")), len(made_n)
            XT.now_ns = lambda: 300
            name_past = Path(members_of(w_u, "sp500", 50e6).filename).name
            members_of(w_u, "sp500", 50e6)
            f_past, keys_past, n_past = files_m() - f0_m - f_at, set(_dq3._cache(w_u, "membership")) - keys_at, len(made_n)
            XT.now_ns = lambda: 200
            w_u2 = world_m()
            w_u2["matrix"]["units"] = Units(["A", "B"], "rig-members")
            name_again = Path(members_of(w_u2, "sp500", 50e6).filename).name
            f_again, keys_again, n_again = files_m() - f0_m - f_at - f_past, set(_dq3._cache(w_u2, "membership")), len(made_n)
        finally:
            XT.now_ns = now_m
            _PENDING.pop("rig-members", None)
        chk("THE MEMBERSHIP IS KEYED BY THE UNITS AT NOW: the clock before B's split and past it, in one process - two keys in the world's cache and two kept files: before it "
            "a file of its own (B read in the units traded), past it the cells' own (the file of the same world with no units); asked again, nothing made; another world at "
            "the first clock the first key and the first file, nothing made",
            len(f_at) == 1 and name_at in f_at and name_past == name_plain != name_at and not f_past and len(keys_at) == 1 and len(keys_past) == 1 and keys_again == keys_at
            and name_again == name_at and not f_again and (n_at, n_past, n_again) == (n0_m + 1, n0_m + 1, n0_m + 1),
            (name_plain, name_at, name_past, name_again, sorted(f_past), len(keys_at), len(keys_past), (n0_m, n_at, n_past, n_again)))
        # FOUR PROCESSES MAKE ONE MEMBERSHIP AT ONCE (2026-12-30: the refresh, the server, the maker and the trader each made the world set's in one second, and the refresh's map of it was
        # refused): forty names, each absent, asked of members_of at the same moment by each - no process meets an exception, all map the same bytes, one file a name and nothing part-written stays
        import subprocess as _spm
        child_m = ("import sys, time, json, hashlib; sys.path.insert(0, %r)\n"
                   "import env, numpy as np, paths, world\n"
                   "from pathlib import Path\n"
                   "paths.KEPT = Path(%r)\n"
                   "st = np.arange(1, 1001, dtype=np.int64) * 100\n"
                   "recs = [{'t': 'T%%d' %% i, 'row': i, 'first': 0, 'last': 999, 'sp': [[100, 50000 + i * 10]], 'holder': True, 'label': 'T%%d' %% i, 'kind': 'stock', 'type': 'CS'} for i in range(1000)]\n"
                   "w = lambda k: {'matrix': {'starts': st, 'ends': st + 100, 'file': '@world~at-once%%d.bin' %% k, 'digests': None}, 'recs': recs, 'mtime': ('rig', k)}\n"
                   "world.members_of(w(-1), 'sp500', 50e6)\n"
                   "print('ready', flush=True); t0 = float(sys.stdin.readline()); met, held, h = [], [], hashlib.sha256()\n"
                   "for k in range(40):\n"
                   "    d = w(k)\n"
                   "    while time.time() < t0 + k * 0.1:\n"
                   "        pass\n"
                   "    try:\n"
                   "        held.append(world.members_of(d, 'sp500', 50e6)); h.update(np.asarray(held[-1]).tobytes())\n"
                   "    except OSError as e:\n"
                   "        met.append(str(e))\n"
                   "print(json.dumps([met, h.hexdigest(), int(sum(int(x.sum()) for x in held))]))\n") % (str(HERE.parent), str(member_root / "at once"))
        ps_m = [_spm.Popen([sys.executable, "-c", child_m], stdin=_spm.PIPE, stdout=_spm.PIPE, text=True) for _k in range(4)]
        for p_ in ps_m:
            p_.stdout.readline()
        at_m = time.time() + 0.3
        for p_ in ps_m:
            p_.stdin.write("%r\n" % at_m)
            p_.stdin.flush()
        outs_m = [json.loads(p_.communicate()[0]) for p_ in ps_m]
        met_m, files_at = [m_ for o_ in outs_m for m_ in o_[0]], [p_.name for p_ in (member_root / "at once" / "members").iterdir()]
        chk("...MADE BY FOUR PROCESSES AT ONCE, ONE FILE A NAME AND NO ONE REFUSED: forty absent memberships asked at the same moment by each - no exception, the same bytes in all four, 41 files, none part-written",
            not met_m and len({o_[1] for o_ in outs_m}) == 1 and outs_m[0][2] > 0 and len(files_at) == 41 and all(n_.endswith(".bin") for n_ in files_at), (len(met_m), met_m[:1], [o_[1:] for o_ in outs_m], len(files_at)))
        listed_ = member_root / "members" / ("sp500~%s~w0.bin" % ("k9" * 20)[:CODE_IN_NAME])
        gone_ = member_root / "members" / ("sp500~%s~w0.bin" % ("zz" * 20)[:CODE_IN_NAME])
        listed_.write_bytes(b"x")
        gone_.write_bytes(b"x")
        codes_was = releases.codes
        releases.codes = lambda name, at=None: {"k9" * 20} if name == "members" else set()
        try:
            for k_ in range(1, 7):                                             # six new memberships
                members_of(world_m(file_="@world~beside%d.bin" % k_), "sp500", 50e6)
        finally:
            releases.codes = codes_was
        chk("A MEMBERSHIP MADE REMOVES NONE: another release's file and a code no release runs both stand through six new memberships - a kept file goes only when the disk needs its room, by the machine's keeper (keeper.py)",
            listed_.exists() and gone_.exists(), (listed_.exists(), gone_.exists()))
    finally:
        paths.KEPT, g2["_members_made"] = kept_was, made_was
        del _dq3
    took = mapped.take([2, 0])
    chk("Matrix.take: the same candles for the names asked, a view of the same cells, their identity their own in the whole matrix",
        took.ids == ["C", "A"] and took.view and np.array_equal(took.vals("c", 0, 6, masked=False), cells_d[[2, 0]][:, :, FIELDS.index("c")], equal_nan=True) and np.array_equal(read_ids(took, 4), read_ids(mapped, 4)[[2, 0]])
        and took.vals("c", 0, 6, masked=False).shape == (2, 6) and hashed.take([1]).ids == ["B"] and np.array_equal(read_ids(hashed.take([1]), 3), read_ids(hashed, 3)[[1]]))
    other_slot = Matrix("rig", 0.0, "1D", EVERY_PART, 700, 800, ["A", "B", "C"], np.array([700], dtype=np.int64), np.array([800], dtype=np.int64), FIELDS, np.ones((3, 1, len(FIELDS))), None, 0, np.ones((3, 1), dtype=bool), np.zeros(1, dtype=np.int64), False)
    read_one = Joined(hashed, other_slot)
    cells_b = cells_d.copy()
    cells_b[1, 0, 0] = 9.0
    chk("A READ OVER SEVERAL NAMES IS COMPOSED: set_id moves with a candle of any of them and with who was in the set, stands when nothing it read moved, and over a matrix read as one reads the settled piece without touching the tail; settled_m says where that piece ends",
        set_id(mapped, 4) == set_id(hashed, 4) and set_id(mapped, 4) != set_id(mapped, 5) and set_id(read_one, 6) == set_id(hashed, 6) and settled_m(read_one) == 6 and settled_m(hashed) == 6
        and set_id(Matrix("rig", 0.0, "1D", EVERY_PART, 100, 700, ["A", "B", "C"], st_d, st_d + 100, FIELDS, cells_b, None, 0, mem_d, keep_d, False), 4) != set_id(hashed, 4)
        and set_id(Matrix("rig", 0.0, "1D", EVERY_PART, 100, 700, ["A", "B", "C"], st_d, st_d + 100, FIELDS, cells_d, None, 0, np.where(np.arange(18).reshape(3, 6) == 1, False, mem_d), keep_d, False), 4) != set_id(hashed, 4))
    moved_b = moved(lambda c_: c_.__setitem__((1, 2, 0), 1.25))
    some_moved = Matrix("rig", 0.0, "1D", EVERY_PART, 200, 700, ["B"], some.starts, some.ends, FIELDS, cells_d, np.array([1]), 0, some.member, some.kept, True, cols=np.array([1, 3, 5]), digests=moved_b)
    chk("...a matrix holding some of the cube's slots reads the stretch from its first to its last, so a candle between them that it never read can only ask again; it never misses one it did read",
        (read_ids(some_moved, 2) != read_ids(some, 2)).all() and np.array_equal(read_ids(some_moved, 1), read_ids(some, 1)))
    import identity as idn_
    import kept as kept_
    walked = lambda: kept_._made(_facts_roots(), False, ())       # walked afresh: code_id itself walks once per process, whose code is one version
    facts_code_, records_was = _facts_code(), idn_.records
    idn_.records = lambda *a_, **k_: None
    facts_code_moved = walked()
    idn_.records = records_was
    import sp500_universe as spu_
    asof_was = spu_.set_over
    spu_.set_over = lambda *a_, **k_: None
    facts_code_index = walked()
    spu_.set_over = asof_was
    chk("THE LEDGER DECIDES WHO A RECORD IS AND THE INDEX'S RULE WHO IS IN IT: a change of either's code moves the facts' code, so the next pass builds the facts and only the rows they moved are laid again",
        facts_code_moved != facts_code_ and facts_code_index != facts_code_ and _facts_code() == facts_code_ == walked() + "+" + _curated())
    here_ = (_cube_code(), _facts_code())
    chk("A BUILD'S KEY IS THE CODE THAT DECIDES WHAT IT WRITES: a comment and a docstring inside the laying, a new function, a rig's edit anywhere else in this file move neither the cube's code nor the facts' - no cube laid again",
        copy_with(lambda s: s.replace("def lay(slot_starts, starts, cols, cube_row, fields=FIELDS):\n", "def lay(slot_starts, starts, cols, cube_row, fields=FIELDS):\n    # a comment\n", 1).replace("Place a security's candles", "Place a security's own candles", 1).replace("def facts_path():", "def a_new_thing():\n    return 1\n\n\ndef facts_path():", 1)) == here_)
    laid_else = copy_with(lambda s: s.replace("cube_row[j, f_i] = cols[f]", "cube_row[j, f_i] = cols[f] * 2", 1))
    read_else = copy_with(lambda s: s.replace('return candles.read_reading(name, size, a, b, parts, {"by_t": world["by_t"]})', 'return candles.read_reading(name, size, a, b, parts, {"by_t": world})', 1))
    kept_else = copy_with(lambda s: s.replace("        ids[0] = MIXED\n", "        ids[0] = 0\n", 1))
    fields_else = copy_with(lambda s: s.replace('FIELDS = ("o", "h", "l", "c", "v", "vw", "n")', 'FIELDS = ("o", "h", "l", "c", "v", "vw")', 1))
    facts_else = copy_with(lambda s: s.replace('"kind": "commodity" if (holder and label in comm) else "stock",', '"kind": "commodity" if (holder and label in comm) else "stock2",', 1))
    import importlib.util as _iu
    import scratch
    with scratch.block() as d_:
        p_ = Path(d_) / "world_pulled.py"
        p_.write_text(HERE.read_text(encoding="utf-8"), encoding="utf-8")
        spec_ = _iu.spec_from_file_location("world_pulled", p_)
        loaded = _iu.module_from_spec(spec_)
        spec_.loader.exec_module(loaded)
        before = loaded._cube_code()
        p_.write_text(HERE.read_text(encoding="utf-8").replace("cube_row[j, f_i] = cols[f]", "cube_row[j, f_i] = cols[f] * 2", 1), encoding="utf-8")
        under = loaded._cube_code()
        spec2 = _iu.spec_from_file_location("world_pulled", p_)
        fresh = _iu.module_from_spec(spec2)
        spec2.loader.exec_module(fresh)
        chk("...THE CODE HASHED IS THE CODE LOADED: a pull changing the laying under a running process moves nothing that process keys by; the process started after it reads the new code",
            before == under and fresh._cube_code() != before)
    chk("...and a change to how a cell is laid, how its candles are read, what a row keeps of what it read or which fields it keeps moves the cube's code alone; a change to how a record is built moves the facts' alone",
        laid_else[0] != here_[0] and laid_else[1] == here_[1] and read_else[0] != here_[0] and kept_else[0] != here_[0] and kept_else[1] == here_[1] and fields_else[0] != here_[0] and facts_else[0] == here_[0] and facts_else[1] != here_[1],
        (laid_else, read_else, kept_else, fields_else, facts_else))
    try:
        lay(ss, np.array([ss[1] + 1]), cols, cube[1]); bad = False
    except ValueError:
        bad = True
    chk("a candle beginning at no slot is refused, naming it", bad)
    # THE SLOTS A MEASURE READS: begun at or after a, ended by b; a stretch ending inside a candle leaves it out, unless that candle is under way at the clock
    H = 3_600 * 10 ** 9; now = XT.now_ns()
    st4 = np.array([now - 40 * H, now - 30 * H, now - 20 * H, now - 10 * H], dtype=np.int64)
    settled = Matrix("full", 0.0, "10h", EVERY_PART, int(st4[0]), int(st4[-1] + 10 * H), ["A"], st4, st4 + 10 * H, FIELDS, np.zeros((1, 4, len(FIELDS))), None, 0, np.ones((1, 4), dtype=bool), np.arange(4), False)
    under = Matrix("full", 0.0, "10h", EVERY_PART, int(st4[0]), int(now + 5 * H), ["A"], st4, np.append(st4[:3] + 10 * H, now + 5 * H), FIELDS, np.zeros((1, 4, len(FIELDS))), None, 0, np.ones((1, 4), dtype=bool), np.arange(4), False)
    chk("A STRETCH ENDING INSIDE A CANDLE HOLDS IT AS IT STANDS THERE (2026-10-14: the matrix builds it cut at the end); the slot before a moment is the one holding it, or the last ended by it at a boundary",
        settled.slots(int(st4[1]), int(now - 5 * H)) == (1, 4) and settled.slots(int(st4[1]), int(st4[3] + 10 * H)) == (1, 4) and settled.before(int(now - 5 * H)) == 3 and settled.before(int(st4[1])) == 0 and settled.before(int(st4[0])) == -1,
        (settled.slots(int(st4[1]), int(now - 5 * H)), settled.before(int(now - 5 * H))))
    chk("the candle under way at the clock is read as what it holds so far: a stretch ending inside it holds it, and it is the slot before a moment inside it",
        under.slots(int(st4[1]), int(now - 5 * H)) == (1, 4) and under.before(int(now - 5 * H)) == 3 and under.slots(int(st4[1]), int(st4[3])) == (1, 3),
        (under.slots(int(st4[1]), int(now - 5 * H)), under.before(int(now - 5 * H))))
    # A STRETCH REACHING PAST THE KEPT END, READ AS ONE: the settled piece (A, B over three slots) and the tail (B, and C joining the set there, one slot under way) joined
    cl = np.full((2, 3, len(FIELDS)), np.nan); cl[0, :, FIELDS.index("c")] = [1.0, 2.0, 3.0]; cl[1, :, FIELDS.index("c")] = [10.0, 20.0, 30.0]
    left = Matrix("full", 0.0, "10h", EVERY_PART, int(st4[0]), int(st4[3]), ["A", "B"], st4[:3], st4[:3] + 10 * H, FIELDS, cl, None, 0, np.array([[True, True, False], [True, True, True]]), np.arange(3), False)
    cr = np.full((2, 1, len(FIELDS)), np.nan); cr[0, 0, FIELDS.index("c")] = 40.0; cr[1, 0, FIELDS.index("c")] = 50.0
    right = Matrix("full", 0.0, "10h", EVERY_PART, int(st4[3]), int(now + 5 * H), ["B", "C"], st4[3:], np.array([now + 5 * H]), FIELDS, cr, None, 0, np.ones((2, 1), dtype=bool), np.array([2]), False)
    J = Joined(left, right)
    v = J.vals("c", 0, 4)
    chk("JOINED: the names are the whole stretch's - the settled piece's, then C, which joins the set in the tail alone; its closes over the whole stretch read the settled piece then the tail (A, out of the set on the third slot and with no tail: NaN there; C, in neither the set nor the settled piece before the tail: NaN there); the membership and the slots follow",
        J.ids == ["A", "B", "C"] and J.row == {"A": 0, "B": 1, "C": 2} and J.m == 4 and v[1].tolist() == [10.0, 20.0, 30.0, 40.0] and v[0, :2].tolist() == [1.0, 2.0] and np.isnan(v[0, 2]) and np.isnan(v[0, 3])
        and np.isnan(v[2, :3]).all() and v[2, 3] == 50.0 and np.isnan(J.vals("c", 0, 3, masked=False)[2]).all()
        and J.member.tolist() == [[True, True, False, False], [True, True, True, True], [False, False, False, True]] and J.kept.tolist() == [0, 1, 2, 2] and int(J.ends[-1]) == now + 5 * H, (J.ids, v.tolist(), J.member.tolist()))
    chk("...a read across the seam and one inside the tail: masked, A's third slot (out of the set) reads NaN; the tail's slot is the one under way at the clock",
        J.vals("c", 2, 4)[1].tolist() == [30.0, 40.0] and np.isnan(J.vals("c", 2, 3)[0, 0]) and J.vals("c", 2, 3, masked=False)[0, 0] == 3.0 and J.vals("c", 3, 4)[1, 0] == 40.0
        and J.slots(int(st4[1]), int(now - 5 * H)) == (1, 4) and J.before(int(now - 5 * H)) == 3, J.vals("c", 2, 4).tolist())
    none = Matrix("full", 0.0, "10h", EVERY_PART, int(st4[3]), int(st4[3]) + 1, ["B"], np.zeros(0, dtype=np.int64), np.zeros(0, dtype=np.int64), FIELDS, np.full((1, 0, len(FIELDS)), np.nan), None, 0, np.zeros((1, 0), dtype=bool), np.zeros(0, dtype=np.int64), False)
    J0 = Joined(left, none)
    chk("...a tail holding no slot (the clock before the first candle of the day has begun): the joined matrix is the settled piece",
        J0.m == 3 and J0.ids == ["A", "B"] and np.array_equal(J0.vals("c", 0, 3), left.vals("c", 0, 3), equal_nan=True) and J0.member.shape == (2, 3) and J0.before(int(st4[3]) + 1) == 2, (J0.m, J0.vals("c", 0, 3).tolist()))
    whole_id = lambda X, k_: _digests(np.stack([X.vals(f, 0, k_, masked=False) for f in X.fields], axis=2), X.starts[:k_], X.fields)[:, -1]
    same_id = [np.array_equal(read_ids(Joined(left, right), k_), whole_id(J, k_)) for k_ in range(1, 5)]
    read_ids(Joined(left, right), 4)
    left.vals = lambda *a_, **k_: (_ for _ in ()).throw(AssertionError("a settled cell read again"))
    try:
        again_id, settled_read = read_ids(Joined(left, right), 4), False
    except AssertionError:
        again_id, settled_read = None, True
    finally:
        del left.vals
    chk("A READ AS ONE IS ITS PIECES' READS COMPOSED: over a matrix read as one, the identity through every slot is the whole stretch's own (A, which the tail lacks, and C, which the settled piece lacks, as candles with nothing in them "
        "there), and a matrix read as one made again reads no settled cell again (it hashed every cell of the stretch for each one made: a rank over the S&P 500 read as of a moment inside a candle, 0.4 s a name)",
        all(same_id) and not settled_read and np.array_equal(again_id, whole_id(J, 4)), (same_id, settled_read))
    # THE SLOT UNDER WAY IS KEPT BY THE REPLY IT WAS READ FROM (2026-10-31, 2026-11-01): a stretch reaching past the moment the store's
    # candles are final through is read as the final candles kept under their own key and the rest as far as the market's data reaches,
    # kept by the reply - asked again with the same reply: never read again; with the next: what the store holds then
    import candles as _cn
    days3 = [d for d in cal.dates if d >= "2024-03-04"][:3]
    st3 = XT.stretches(cal, [(d, d) for d in days3])
    ss3 = np.array([s for s, _e in st3], dtype=np.int64)
    se3 = np.array([e for _s, e in st3], dtype=np.int64)
    rec_a = {"t": "A", "row": 0, "first": 0, "last": 2}
    ds_h = {"matrix": {"size": "1D", "starts": ss3, "ends": se3, "cube": np.zeros((1, 3, len(FIELDS))), "row": {"A": 0}}, "recs": [rec_a], "by_t": {"A": rec_a}, "mtime": "rig-under-way"}
    hour = XT.size_named(1, "hour")
    ver, asked = [1.0], []

    def rows_h(sid, size, t0=None, t1=None, parts=None, pool=False, flow=False, progress=None, world=None):
        sl = XT.slots(cal, t0, t1, size, parts)
        asked.append((int(t0), int(t1)))
        n_ = len(sl)
        out = {f: np.full(n_, ver[0]) for f in FIELDS}
        out["start"], out["end"] = np.array([s for s, _e in sl], dtype=np.int64), np.array([e for _s, e in sl], dtype=np.int64)
        return out
    rows_was, laid_was, ahead_was, known_was = _cn.rows, globals()["laid_through"], _cn.live_ahead, _cn.known_by
    s3 = int(XT.parts_ns(cal, days3[2])[0])                                    # the third day's start: from here the store can still write
    a3, b3 = int(ss3[0]), int(se3[2])
    reply = [b3, "the first reply"]                                            # how far the market's data reaches, and the reply it was read from
    _cn.rows, _cn.live_ahead = rows_h, (lambda *a, **k: None)
    globals()["laid_through"] = lambda ds_, size_: s3                          # this hand world holds the candles through the third day's start
    _cn.known_by = lambda t: (min(int(t), reply[0]), reply[1])
    try:
        j1 = matrix(ds_h, "full", 0.0, hour, a3, b3, EVERY_PART, ids=["A"])
        ver[0], n1 = 2.0, len(asked)
        j1b = matrix(ds_h, "full", 0.0, hour, a3, b3, EVERY_PART, ids=["A"])   # the same reply: never read again
        n1b = len(asked)
        reply[1] = "the next reply"
        j2 = matrix(ds_h, "full", 0.0, hour, a3, b3, EVERY_PART, ids=["A"])
        fin = matrix(ds_h, "full", 0.0, hour, a3, s3, EVERY_PART, ids=["A"])
        reply[0], reply[1] = s3 + 3 * 3_600 * XT.NS + 1, "a reply reaching three hours into the day"
        jr = matrix(ds_h, "full", 0.0, hour, a3, b3, EVERY_PART, ids=["A"])
        t1_live = asked[-1][1]
        reply[0], reply[1] = s3 + 5 * 3_600 * XT.NS + 1, "a reply reaching five hours in"
        scrub = s3 + 2 * 3_600 * XT.NS + 1
        matrix(ds_h, "full", 0.0, hour, a3, scrub, EVERY_PART, ids=["A"])
        t1_scrub = asked[-1][1]
        reply[0] = s3 + 3 * 3_600 * XT.NS + 1
        rec_v = {"t": "A", "row": 0, "first": 0, "last": 2, "sp": [[int(ss3[0]), int(se3[2])]], "holder": True, "label": "A", "kind": "stock", "type": "CS"}
        full_v = {"matrix": ds_h["matrix"], "recs": [rec_v], "by_t": {"A": rec_v}, "mtime": "rig-as-of-full"}
        view_v = {"matrix": ds_h["matrix"], "recs": [rec_v], "by_t": {"A": rec_v}, "mtime": ("rig-as-of", 1), "_full": full_v, "_H": 0, "_born": np.array([0])}   # a world as of a moment: one day closed
        b_v = int(XT.slots(cal, int(ss3[1]), int(se3[1]), hour, EVERY_PART)[2][1])     # three candles into the day not closed
        on_v = matrix(view_v, "sp500", 0.0, hour, a3, b_v, EVERY_PART)
        kept_v = matrix(view_v, "sp500", 0.0, "1D", a3, int(se3[1]), EVERY_PART)
        kept_z = ds_h["matrix"]["size"]                                    # the size the hand world's cube is laid at
        mid_v = matrix(ds_h, "full", 0.0, kept_z, a3 + 1, int(se3[1]), EVERY_PART, ids=["A"])
        mid_last = matrix(ds_h, "full", 0.0, kept_z, int(ss3[1]) + 1, int(se3[1]), EVERY_PART, ids=["A"])
        fit_mid = fit(ds_h, "full", 0.0, kept_z, a3 + 1, int(se3[1]), EVERY_PART, ids=["A"])
        past_v = matrix(view_v, "sp500", 0.0, hour, int(ss3[1]), b_v, EVERY_PART)
        fit_v = fit(view_v, "sp500", 0.0, hour, a3, b_v, EVERY_PART)
        before_ = a3 - 4 * 86_400 * XT.NS                                  # a stretch begun on trading days before the world's first
        pre_view = matrix(ds_h, "full", 0.0, kept_z, before_, int(se3[1]), EVERY_PART, ids=["A"])   # the kept size, ended on a candle's end: a view of the kept cube
        pre_built = matrix(ds_h, "full", 0.0, hour, before_, int(se3[1]), EVERY_PART, ids=["A"])    # another size: built from the calendar's slots
        pre_fit = [fit(ds_h, "full", 0.0, z_, before_, int(se3[1]), EVERY_PART, ids=["A"])[1] for z_ in (kept_z, hour)]   # what fit says each would be, without building it
        pre_owned = len(XT.slots(cal, begins(ds_h["matrix"], before_, kept_z, EVERY_PART), int(se3[1]), kept_z, EVERY_PART))   # the kept size's slots from where the stretch begins in the world: the view's
    finally:
        _cn.rows, _cn.live_ahead, _cn.known_by = rows_was, ahead_was, known_was
        globals()["laid_through"] = laid_was
    chk("A STRETCH IN A WORLD AS OF A MOMENT, ENDING ON A DAY NOT CLOSED, ANSWERS (it failed in numpy's words): the world's own days, a slot on the day not closed taking the last it holds; a stretch at the kept size the same; one wholly past its days too; fit says the same",
        on_v.ids == ["A"] and on_v.m == len(XT.slots(cal, a3, b_v, hour, EVERY_PART)) and bool(np.asarray(on_v.member).all()) and on_v.member.shape == (1, on_v.m)
        and kept_v.ids == ["A"] and kept_v.m == 2 and kept_v.member.shape == (1, 2) and past_v.ids == ["A"] and past_v.m == 3 and past_v.member.shape == (1, 3) and fit_v[0] == 1, (on_v.member.shape, kept_v.member.shape, past_v.member.shape, fit_v))
    chk("A VIEW OF THE KEPT CUBE HOLDS THE SLOTS BEGUN IN ITS STRETCH, AT EVERY SIZE ALIKE: a stretch beginning inside one of its slots holds the slots after it alone, one beginning inside its last "
        "slot none, as the calendar's slots say, and fit says the same (it held the slot it began inside, whole: a world read as of a moment inside a candle held that candle twice, the second time with what came after the moment)",
        mid_v.m == 1 and int(mid_v.starts[0]) == int(ss3[1]) and mid_v.m == len(XT.slots(cal, a3 + 1, int(se3[1]), kept_z, EVERY_PART)) and mid_last.m == 0 and fit_mid[1] == 1,
        (mid_v.m, [XT.wall(int(x)) for x in mid_v.starts], mid_last.m, fit_mid))
    chk("THE WORLD BEGINS AT ITS FIRST MOMENT, BY EVERY PATH (2026-12-15: a pane's grid held two calendar days before the data's first when its end reached into a candle, none when it did not): a stretch begun on trading days before the world's first holds no slot ended by then - the kept cube's view and a matrix built from the calendar's slots alike",
        pre_view.m == 2 and int(pre_view.starts[0]) == a3 and pre_built.m == len(XT.slots(cal, a3, int(se3[1]), hour, EVERY_PART)) and int(pre_built.starts[0]) >= a3,
        (pre_view.m, pre_built.m, [XT.wall(int(x)) for x in pre_built.starts[:2]], XT.wall(a3)))
    chk("...AND fit SAYS WHAT THE MATRIX WOULD BE, BY THE ONE OWNER OF WHERE A STRETCH BEGINS (begins): over the stretch begun four days before the world's first, fit's slots are the view's at the kept size and the built matrix's at another, and the kept size's slots counted from where the stretch begins are the view's (fit counted every slot of the stretch: the menu's reach and its bytes said slots no matrix holds)",
        pre_fit == [pre_view.m, pre_built.m] and pre_owned == pre_view.m, (pre_fit, pre_view.m, pre_built.m, pre_owned))
    chk("A READ IS TO THE STRETCH'S END, AND THE END NAMES ITS REPLY (2026-11-06): past the data's reach a name's candles are read to the reach the stretch was cut at - the store reads the reply it is the reach of, however many land mid-pass (candles' and candle_store's rigs); a moment before the reach reads to itself, the candle as it stood",
        t1_live == s3 + 3 * 3_600 * XT.NS + 1 and t1_scrub == scrub, (t1_live, s3 + 3 * 3_600 * XT.NS + 1, t1_scrub, scrub))
    c1, c1b, c2 = j1.vals("c", 0, j1.m), j1b.vals("c", 0, j1b.m), j2.vals("c", 0, j2.m)
    k3 = int(np.searchsorted(j2.starts, s3))
    chk("THE SLOT UNDER WAY IS KEPT BY THE REPLY IT WAS READ FROM: a stretch reaching past the moment the store's candles are final through is the final candles kept under their own key "
        "(asked again: the same matrix, never read again) and the rest as far as the data reaches (asked again with the same reply: never read again; with the next: what the store holds then)",
        isinstance(j1, Joined) and np.all(c1 == 1.0) and np.all(c1b == 1.0) and n1b == n1 and 0 < k3 < j2.m and np.all(c2[0, :k3] == 1.0) and np.all(c2[0, k3:] == 2.0)
        and asked[n1:n1 + 1] == [(s3, b3)] and fin is j1.left is j2.left, (c2.tolist(), asked))
    chk("...THE WORLD AS ITS DATA REACHES: a reply reaching three hours into the day lays the stretch to there - the candles begun after it, nothing of which has come, not laid",
        int(jr.starts[-1]) <= reply[0] < int(jr.ends[-1]) and jr.m == k3 + 4 and int(jr.ends[-1]) - int(jr.starts[-1]) > 0, (jr.m, k3, [XT.wall(int(x))[11:16] for x in jr.starts[k3:]]))
    # THE FLOOR OVER SLOTS: five 1-day slots, then the same five trading days as 15-minute slots - the same verdicts at the days' ends; inside a day the previous day's verdict holds
    week = XT.stretches(cal, [(d, d) for d in ("2024-03-04", "2024-03-05", "2024-03-06", "2024-03-07", "2024-03-08")])
    ds = np.array([s for s, _e in week], dtype=np.int64); de = np.array([e for _s, e in week], dtype=np.int64)
    close = np.array([10.0, 10.0, 10.0, 10.0, 10.0]); shares = np.array([1e6, 3e6, 5e6, 7e6, 9e6])   # dollars 10M, 30M, 50M, 70M, 90M
    m1 = floor_mask(cal, ds, de, close, shares, floor=45e6, look=3, min_obs=2)
    chk("the floor at 1-day slots by hand (look 3, min 2, floor $45M; dollars 10, 30, 50, 70, 90 M): medians - , 20, 30, 50, 70 -> F F F T T",
        m1.tolist() == [False, False, False, True, True], m1.tolist())
    fine = XT.slots(cal, week[0][0], week[-1][1], "15m", EVERY_PART)        # every quarter-hour of the five trading days, 00:00 to 00:00
    fs = np.array([s for s, _e in fine], dtype=np.int64); fe = np.array([e for _s, e in fine], dtype=np.int64)
    unit_of = np.searchsorted(ds, fs, side="right") - 1
    c15 = np.full(len(fine), np.nan); v15 = np.full(len(fine), np.nan)
    for g in range(5):
        sel = np.flatnonzero(unit_of == g)
        c15[sel] = close[g]; v15[sel] = shares[g] / len(sel)                       # the unit's shares spread over its candles: the unit's sum is the same number
    m15 = floor_mask(cal, fs, fe, c15, v15, floor=45e6, look=3, min_obs=2)
    last_of = [int(np.flatnonzero(unit_of == g)[-1]) for g in range(5)]            # the slot ending at the trading day's end (00:00)
    first_of = [int(np.flatnonzero(unit_of == g)[0]) for g in range(5)]
    at_close = [int(np.flatnonzero((unit_of == g) & (fe == XT.parts_at(cal, ds[g])[2]))[0]) for g in range(5)]   # the session's last candle (ending 16:00)
    chk("the same trading days as 15-minute slots (every part): the slot ending at a day's end carries the day's verdict (F F F T T), the day's first slot and the "
        "session's last candle (16:00 - the trading day has not ended) the previous day's (F F F F T) - one rule, the same number at every size",
        [bool(m15[k]) for k in last_of] == [False, False, False, True, True] and [bool(m15[k]) for k in first_of] == [False, False, False, False, True]
        and [bool(m15[k]) for k in at_close] == [False, False, False, False, True], ([bool(m15[k]) for k in last_of], [bool(m15[k]) for k in first_of], [bool(m15[k]) for k in at_close]))
    # THE UNIVERSES' CUBE AT A SIZE (2026-11-03): laid from a hand world through the calendar's end, a view of it for the names it holds
    # whole (every part, the session alone), continued in place as the store settles, a row laid again over a correction or changed
    # inputs, a name that joins in a free row, a new file when the builder changed; a name the archive still lacks after asking read
    # through the accessor
    import candle_store as _cs2
    import dataset_query as _dq2
    G = globals()                                                              # the floor rig's loop above rebound g
    cube_of = G["cube"]                                                        # the hand matrix above is named cube too
    days4 = [d for d in cal.dates if d >= "2024-03-04"][:4]
    st4d = XT.stretches(cal, [(d, d) for d in days4])
    ss4 = np.array([s for s, _e in st4d], dtype=np.int64)
    se4 = np.array([e for _s, e in st4d], dtype=np.int64)
    recs4 = {t_: {"t": t_, "row": i_, "first": 0, "last": 3} for i_, t_ in enumerate(("A", "B", "L", "N"))}
    ds_c = {"matrix": {"size": "1D", "starts": ss4, "ends": se4, "cube": np.zeros((4, 4, len(FIELDS))), "row": {t_: i_ for i_, t_ in enumerate(("A", "B", "L", "N"))}},
            "recs": list(recs4.values()), "by_t": recs4, "mtime": "rig-cube", "built": "rig-cube"}
    facts_c = {"built": "rig-cube", "securities": [{"t": t_, "holder": True, "stretches": [[t_, int(ss4[0]), int(se4[-1])]], "split_moments": [], "life": [0, None]} for t_ in ("A", "B", "L")]}
    names_c = ["A", "B", "L"]
    lacking = {"L"}
    asked_c = []
    vday, over = [1.0, 1.0, 1.0, 1.0], {}                                     # THE HAND STORE: each of the four days' close for every name, and (name, day) -> a name's own close there

    def hand_c(sid, size, t0, t1, parts=EVERY_PART):
        sl = XT.slots(cal, t0, t1, size, parts)
        st = np.array([s for s, _e in sl], dtype=np.int64)
        k_ = np.clip(np.searchsorted(day_start, st, side="right") - 1, 0, 3)
        vals = np.array([over.get((sid, int(x)), vday[int(x)]) for x in k_], dtype=np.float64)
        out = {f: vals.copy() for f in FIELDS}
        out["start"], out["end"] = st, np.array([e for _s, e in sl], dtype=np.int64)
        return out

    def rows_c(sid, size, t0=None, t1=None, parts=None, pool=False, flow=False, progress=None, world=None):
        q_ = _cn._lack()
        if q_ is not None and sid in lacking:
            q_.lacked = True
        asked_c.append((sid, int(t0), int(t1), tuple(parts)))
        return hand_c(sid, size, t0, t1, parts)
    day_start = [int(XT.parts_ns(cal, d)[0]) for d in days4]
    day_end = [int(XT.parts_ns(cal, d)[3]) for d in days4]
    settled_c = [day_start[2]]                                                 # the store final through the third day's start: two days settled
    saved = (_cn.rows, _cn.read_reading, _cn.reading, _cn.reading_moved, _cn.reached_through, _cn.live_ahead, _cn.known_by, _dq2._load, G["load_facts"], G["universe_names"], G["WORLD"])
    _cn.rows, _cn.reached_through, _cn.live_ahead = rows_c, (lambda size, sids, ds=None, parts=EVERY_PART, look=None: settled_c[0]), (lambda *a, **k: None)
    _cn.known_by = lambda t: (int(t), None)
    _cn.read_reading, _cn.reading, _cn.reading_moved = _rig_hand_reading([hand_c])
    _dq2._load, G["load_facts"], G["universe_names"] = (lambda: ds_c), (lambda built=None: facts_c), (lambda ds: list(names_c))
    hold_was = G["_hold_facts"]; G["_hold_facts"] = lambda built, hold: G["load_facts"](built)        # the facts stood in memory: the hold is its read (the hold has its own rig)
    tdc = Path(scratch.folder(prefix="orchard-world-cube-"))
    G["WORLD"] = tdc
    _CUBES.clear(); WANTS.clear(); _KEPT.clear()
    a0c = int(ss4[0])
    try:
        class _StoppedL(Exception):
            pass
        tdl = Path(scratch.folder(prefix="orchard-world-cube-laying-"))     # A FIRST LAY STOPPED PART WAY, in a world of its own: its json names the rows laid so far, never brought
        G["WORLD"], every_l, plain_l, rows_l = tdl, G["JSON_EVERY"], _cn.rows, []
        G["JSON_EVERY"] = 0.0

        def stops_l(*a_, **k_):
            if rows_l and a_[0] not in rows_l:
                raise _StoppedL()
            rows_l.append(a_[0])
            return plain_l(*a_, **k_)
        _cn.rows = stops_l
        stopped_l = False
        try:
            keep_cube(hour, log=lambda *_: None)
        except _StoppedL:
            stopped_l = True
        finally:
            _cn.rows, G["JSON_EVERY"] = plain_l, every_l
        _CUBES.clear()
        laying_c = (cube_laid(hour), [held_rows(ds_c, t_, hour, None, None, EVERY_PART) is not None for t_ in names_c])
        chk("TWO CONSUMERS OF ONE FACT AGREE ON A LAY UNDER WAY: a first lay stopped after its first name - the pass's word says laying, one of three, and the readers "
            "are answered from the cube for that name alone",
            stopped_l and laying_c[0] == {"unlaid": "laying (1 of 3 names laid)", "names": 3, "lacking": 2} and laying_c[1] == [t_ == rows_l[0] for t_ in names_c], (stopped_l, rows_l, laying_c))
        G["WORLD"] = tdc
        _CUBES.clear(); WANTS.clear(); _KEPT.clear()
        del asked_c[:]
        shutil.rmtree(tdl, ignore_errors=True)
        before_c = (cube_laid(hour), held_rows(ds_c, "A", hour, None, None, EVERY_PART))
        counts_c = []
        r1 = keep_cube(hour, log=lambda *_: None, said=lambda done_, total_, unit_: counts_c.append((done_, total_, unit_)))
        chk("A LAY SAYS ITS COUNT AS IT GOES (said: its caller's work under way): from 0 of its names to all of them, never back",
            counts_c[0] == (0, 3, "names") and counts_c[-1] == (3, 3, "names") and all(a_[0] <= b_[0] for a_, b_ in zip(counts_c, counts_c[1:])), counts_c)
        C1 = cube_of(hour)
        after_c = (cube_laid(hour), held_rows(ds_c, "A", hour, None, None, EVERY_PART), held_rows(ds_c, "L", hour, None, None, EVERY_PART))
        chk("TWO CONSUMERS OF ONE FACT AGREE: the pass's word for laid (cube_laid) and the readers' (held_rows through cube()) - no cube, not laid and no reader "
            "answered from it; laid whole with L lacking, laid (L said, one of three) and a reader of A answered from the cube, one of L not (the accessor reads it)",
            before_c[0]["unlaid"] == "not laid yet" and before_c[1] is None and after_c[0] == {"unlaid": None, "names": 3, "lacking": 1}
            and after_c[1] is not None and len(after_c[1][0]["start"]) > 0 and after_c[2] is None, (before_c[0], before_c[1] is None, after_c[0], after_c[1] is None, after_c[2] is None))
        j1 = fileio.read_json(cube_json(hour))
        reach1 = int(C1["ends"][np.searchsorted(C1["ends"], settled_c[0], side="right") - 1])
        chk("THE UNIVERSES' CUBE LAID: no cube yet -> a new file with a row per name and room for more, the slots of the one cut over every part from the facts' start through the calendar's end, "
            "A and B laid whole through the last slot the store had settled (the second day's end), L - whose candles the archive lacks - not laid",
            r1["why"] == "no cube yet" and r1["laid"] == 2 and r1["lacking"] == 1 and r1["reach"] == reach1 == day_end[1] and C1["names"] == ["A", "B", "L"] and set(C1["laid"]) == {"A", "B"}
            and j1["shape"][0] == 3 + 64 and int(C1["starts"][0]) == a0c and int(C1["ends"][-1]) == XT.horizon(cal) and (size_folder(hour) / j1["file"]).exists()
            and all(s_ == s2 for s_, s2 in zip(C1["starts"].tolist(), [s for s, _e in XT.slots(cal, a0c, XT.horizon(cal), hour, EVERY_PART)])),
            (r1, C1["names"], sorted(C1["laid"]), j1["shape"], XT.wall(reach1), XT.wall(day_end[1])))
        n_asked = len(asked_c)
        V = matrix(ds_c, "full", 0.0, hour, a0c, reach1, EVERY_PART, ids=["A", "B"])
        Bt = matrix(ds_c, "full", 0.0, hour, a0c, reach1, EVERY_PART, ids=["A", "B", "L"])        # L unlaid: built through the accessor
        n_built = len(asked_c)
        chk("ONE NAME THE CUBE DOES NOT HOLD COSTS ONLY ITSELF: A and B beside the unlaid L are read from the cube, the accessor asked for L alone; A's and B's cells the view's, L's the accessor's",
            [q[0] for q in asked_c[n_asked:n_built]] == ["L"] and np.array_equal(Bt.vals("c", 0, Bt.m)[:2], V.vals("c", 0, V.m), equal_nan=True) and np.all(Bt.vals("c", 0, Bt.m)[2] == 1.0),
            (asked_c[n_asked:n_built], Bt.ids))
        every = XT.slots(cal, a0c, reach1, hour, EVERY_PART)
        chk("A VIEW OF THE CUBE: the names it holds whole over a stretch inside its reach read nothing - a view (no cube of its own), its cells the accessor's cell for cell against the "
            "built matrix that an unlaid name (L) still forces; the built one asked the accessor",
            V.view and not isinstance(V, Joined) and V.ids == ["A", "B"] and V.m == len(every) and n_asked == len(asked_c) - (n_built - n_asked) and n_built > n_asked
            and np.array_equal(V.vals("c", 0, V.m), Bt.vals("c", 0, Bt.m)[:2], equal_nan=True) and np.all(V.vals("c", 0, V.m) == 1.0) and V.nbytes < 10 ** 6 and not Bt.view,
            (V.view, V.m, len(every), n_asked, n_built, V.nbytes))
        S = matrix(ds_c, "full", 0.0, hour, a0c, reach1, _cn.SESSION, ids=["A", "B"])
        sess = XT.slots(cal, a0c, reach1, hour, _cn.SESSION)
        chk("...the session's slots alone: a view too - its slots the session's among the cube's every-part slots (a gap where the pre-market and after-hours slots lie), its cells 1.0",
            S.view and S.m == len(sess) and S.starts.tolist() == [s for s, _e in sess] and np.all(S.vals("c", 0, S.m) == 1.0) and S._cols is not None
            and int(np.diff(S._cols).max()) > 1 and len(asked_c) == n_built, (S.view, S.m, len(sess), S._cols[:6].tolist() if S._cols is not None else None))
        fv = fit(ds_c, "full", 0.0, hour, a0c, reach1, EVERY_PART, ids=["A", "B"])
        fb = fit(ds_c, "full", 0.0, hour, a0c, reach1, EVERY_PART, ids=["A", "B", "L"])
        chk("fit says so: a view costing nothing for the names laid, a build's bytes with L", fv[2] == 0 and fv[3] and fb[2] > 0 and not fb[3], (fv, fb))
        # THE UNITS OF A CUBE'S CELLS AT NOW, ONE CHECK AT EVERY SIZE THE RIG LAYS: A splits 0.5 at the second day's start; the instance's clock at that moment,
        # then one past it, in one process. A view of the cube and a matrix built beside the unlaid L (A's and B's rows copied from the cube) read A's first
        # day in the units known at the clock, and what was read says so; the view read at the split read again past it, and the same asks past it
        sizes_u = (hour, XT.size_named(4, "hour"))
        keep_cube(sizes_u[1], log=lambda *_: None)
        facts_c["securities"][0]["split_moments"] = [[day_start[1], 0.5]]
        _PENDING.pop("rig-cube", None)
        pinned_u, units_u = XT._PINNED, {}
        at_ms = day_start[1] // 1_000_000
        rows_u = lambda C_: [C_["row"]["A"], C_["row"]["B"]]
        try:
            for z_u in sizes_u:
                _CUBES.clear()
                XT._PINNED = str(at_ms)
                C_u = cube_of(z_u)
                V_at = None
                for when_u, ms_u in (("at", at_ms), ("past", at_ms + 1)):
                    XT._PINNED = str(ms_u)
                    Vu = matrix(ds_c, "full", 0.0, z_u, a0c, day_end[0], EVERY_PART, ids=["A", "B"])
                    Bu = matrix(ds_c, "full", 0.0, z_u, a0c, day_end[0], EVERY_PART, ids=["A", "B", "L"])
                    V_at = Vu if V_at is None else V_at
                    units_u[(z_u, when_u)] = {"raw": np.asarray(C_u["cube"])[rows_u(C_u)][:, Vu._cols], "own": np.asarray(C_u["digests"])[rows_u(C_u), Vu._cols[-1]],
                                              "view": {f_: Vu.vals(f_, 0, Vu.m, masked=False) for f_ in FIELDS}, "built": {f_: Bu.vals(f_, 0, Bu.m, masked=False)[:2] for f_ in FIELDS},
                                              "again": {f_: V_at.vals(f_, 0, V_at.m, masked=False) for f_ in FIELDS}, "ids": read_ids(Vu, Vu.m).copy(), "ids_again": read_ids(V_at, V_at.m).copy(),
                                              "built_ids": read_ids(Bu, Bu.m)[:2].copy(), "kinds": (Vu.view, Bu.view, Vu.m)}
        finally:
            XT._PINNED = pinned_u
            facts_c["securities"][0]["split_moments"] = []
            _PENDING.pop("rig-cube", None)
            _CUBES.clear()

        def known_u(raw_, f_):                                                 # A's row (the first) as known before its split of 0.5: a price x2, a volume /2, a count as laid
            out_ = raw_[..., FIELDS.index(f_)].copy()
            out_[0] = out_[0] / 0.5 if f_ in ("o", "h", "l", "c", "vw") else out_[0] * 0.5 if f_ == "v" else out_[0]
            return out_
        for z_u in sizes_u:
            at_u, past_u = units_u[(z_u, "at")], units_u[(z_u, "past")]
            raw_u = at_u["raw"]
            same_u = lambda got_, want_: all(np.array_equal(got_[f_], want_(f_)) for f_ in FIELDS)
            chk("THE UNITS OF A CUBE'S CELLS AT NOW (%s): the clock at A's split (0.5) - a view of the cube and a matrix built beside the unlaid L read A's first day in the units "
                "traded (a price x2, a volume /2, a count as laid), B's as laid, and the view's read is the cells' digests with A's factor added" % z_u,
                at_u["kinds"][:2] == (True, False) and at_u["kinds"][2] > 0 and np.isfinite(raw_u).all() and same_u(at_u["view"], lambda f_: known_u(raw_u, f_))
                and same_u(at_u["built"], lambda f_: known_u(raw_u, f_)) and np.array_equal(at_u["ids"][0], at_u["own"][0] + units_id([0.5])[0]) and np.array_equal(at_u["ids"][1], at_u["own"][1]),
                (at_u["kinds"], at_u["view"]["c"][:, :2].tolist(), at_u["built"]["c"][:, :2].tolist(), raw_u[:, :2, FIELDS.index("c")].tolist()))
            chk("...THE CLOCK MOVES PAST THE SPLIT, IN THE SAME PROCESS (%s): the units derived again - the view read at the split, read again, and the same asks made now read the cells "
                "as laid, every read the cells' own digests; the built matrix is another read, A's identity moved and B's not" % z_u,
                same_u(past_u["again"], lambda f_: raw_u[..., FIELDS.index(f_)]) and same_u(past_u["view"], lambda f_: raw_u[..., FIELDS.index(f_)])
                and same_u(past_u["built"], lambda f_: raw_u[..., FIELDS.index(f_)]) and np.array_equal(past_u["ids"], at_u["own"]) and np.array_equal(past_u["ids_again"], at_u["own"])
                and not np.array_equal(past_u["built_ids"][0], at_u["built_ids"][0]) and np.array_equal(past_u["built_ids"][1], at_u["built_ids"][1]),
                (past_u["again"]["c"][:, :2].tolist(), past_u["view"]["c"][:, :2].tolist(), past_u["built"]["c"][:, :2].tolist()))
        n0 = len(asked_c)
        J = matrix(ds_c, "full", 0.0, hour, a0c, day_end[2], EVERY_PART, ids=["A", "B"])          # past the cube's reach: the stretch it holds a view, the rest built
        chk("HOW FAR THE CELLS ARE LAID, ONE ANSWER: laid_through says without building a candle what a matrix past the cube's reach holds as its settled stretch (settled_m)",
            int(J.ends[settled_m(J) - 1]) == laid_through(ds_c, hour) == reach1, (XT.wall(int(J.ends[settled_m(J) - 1])), XT.wall(laid_through(ds_c, hour)), XT.wall(reach1)))
        chk("PAST THE CUBE'S REACH, READ AS ONE: the stretch the cube holds is a view, the third day built for the ask - the accessor asked from the reach on only, the cells 1.0 throughout",
            isinstance(J, Joined) and J.m == len(XT.slots(cal, a0c, day_end[2], hour, EVERY_PART)) and np.all(J.vals("c", 0, J.m) == 1.0)
            and all(t0_ >= reach1 for _s, t0_, _t1, _p in asked_c[n0:]) and len(asked_c) > n0, (type(J).__name__, J.m, [(XT.wall(x[1]), XT.wall(x[2])) for x in asked_c[n0:]]))
        one_ = XT.slots(cal, a0c, reach1, hour, EVERY_PART)[1]
        inside_ = one_[0] + (one_[1] - one_[0]) // 2
        n_in = len(asked_c)
        M_in = matrix(ds_c, "full", 0.0, hour, one_[0], inside_, EVERY_PART, ids=["A", "B"])
        chk("THE CUBE ANSWERS ONLY FOR CANDLES ENDED BY THE MOMENT ASKED: a stretch ending inside a candle the cube holds whole is not read from it - that candle is read as it stood there, through the accessor, to that moment; every name asked",
            not M_in.view and sorted(q[0] for q in asked_c[n_in:]) == ["A", "B"] and all(q[2] == inside_ for q in asked_c[n_in:]), (M_in.view, asked_c[n_in:], inside_))
        n_mix = len(asked_c)
        Jm = matrix(ds_c, "full", 0.0, hour, a0c, day_end[2], EVERY_PART, ids=["A", "L"])          # past the cube's reach with a name it does not hold
        rc_ = int(C1["reach"])
        chk("ONE NAME THE CUBE DOES NOT HOLD, PAST ITS REACH: the stretch it holds asks the accessor for that name alone, the rest of the stretch for both, and it reads as one",
            isinstance(Jm, Joined) and Jm.m == len(XT.slots(cal, a0c, day_end[2], hour, EVERY_PART)) and np.all(Jm.vals("c", 0, Jm.m) == 1.0)
            and all(q[0] == "L" for q in asked_c[n_mix:] if q[1] < rc_) and {q[0] for q in asked_c[n_mix:] if q[1] >= rc_} == {"A", "L"},
            (Jm.m, [q[:2] for q in asked_c[n_mix:]], rc_))

        def as_built(b_, ids_):                                                # the identity beside the matrix's own, and whom the accessor was asked for to say it
            import dataset_query as dq_
            n_, version_was = len(asked_c), _cn.version
            _cn.version = lambda sid, size, t0, t1, ds: (tuple(vday) + tuple(sorted((k_, v_) for (t_, k_), v_ in over.items() if t_ == sid)), False)   # what the hand store answers from
            try:
                I_ = identity(dict(ds_c, by_t=dq_.identity_of(cube_inputs(dict(facts_c, span=[a0c, int(se4[-1])])))["by_t"]), "full", 0.0, hour, a0c, b_, EVERY_PART, ids=ids_)
            finally:
                _cn.version = version_was
            who_ = sorted({q[0] for q in asked_c[n_:]})
            M_ = matrix(ds_c, "full", 0.0, hour, a0c, b_, EVERY_PART, ids=ids_)
            return who_, I_.ids == M_.ids and M_.m > 0 and np.array_equal(read_ids(I_, I_.m), read_ids(M_, M_.m)) and set_id(I_) == set_id(M_), read_ids(I_, I_.m)
        in1, in2 = as_built(reach1, ["A", "L"]), as_built(reach1, ["A", "L"])
        chk("A NAME'S IDENTITY WHERE THE CUBE HOLDS IT, BESIDE ONE IT DOES NOT: the matrix's own, no candle of the held name asked",
            in1[1] and in2[1] and in1[0] == ["L"] and in2[0] == [], (in1[:2], in2[:2]))
        # the store settles the third day: the cube continued in place - the same file, the new slots laid for A and B from the old reach, L still lacking
        vday[2], vday[3], settled_c[0] = 2.0, 2.0, day_start[3]
        n0 = len(asked_c)
        r2 = keep_cube(hour, log=lambda *_: None)
        C2 = cube_of(hour)
        reach2 = int(C2["ends"][np.searchsorted(C2["ends"], settled_c[0], side="right") - 1])
        V2 = matrix(ds_c, "full", 0.0, hour, a0c, reach2, EVERY_PART, ids=["A", "B"])
        kk = int(np.searchsorted(V2.starts, day_start[2]))
        chk("CONTINUED IN PLACE: the third day settled -> the same file, A and B continued from the old reach (the accessor asked from there), their first two days still 1.0 and the "
            "third 2.0 in one view through the new reach; L still lacking",
            r2["why"] is None and r2["continued"] == 2 and r2["again"] == 0 and r2["lacking"] == 1 and C2["file"] == C1["file"] and reach2 == day_end[2] and C2["reach"] == reach2
            and all(t0_ == reach1 and t1_ == reach2 for _s, t0_, t1_, _p in asked_c[n0:] if _s != "L") and V2.view
            and np.all(V2.vals("c", 0, kk) == 1.0) and np.all(V2.vals("c", kk, V2.m) == 2.0) and kk > 0 and V2.m > kk, (r2, C2["file"] == C1["file"], XT.wall(reach2), kk, V2.m))
        # HOW FAR THE WORLD ANSWERS A STRETCH IS ONE RULE, LOOKED AT (held_end) AND ANSWERED (held_rows): the end by hand - of the cube's slots, the last
        # ended by the stretch's end and the cube's reach, where it ends after the stretch's beginning - whatever cuts it
        def far(name_, t0_, t1_):
            on_ = [int(e_) for e_ in C2["ends"] if e_ <= min(C2["reach"], C2["reach"] if t1_ is None else t1_) and (t0_ is None or e_ > t0_)]
            return on_[-1] if on_ and name_ != "L" else None
        e2_, inside_ = [int(e_) for e_ in C2["ends"] if e_ <= reach2], int(C2["ends"][0] - C2["starts"][0]) // 4
        asks_ = [(n_s, t0_, t1_) for n_s in ("A", "L") for t0_, t1_ in ((None, None), (a0c, None), (None, e2_[2]), (None, e2_[2] + inside_), (None, e2_[2] - inside_), (e2_[1], e2_[3]), (e2_[1] - inside_, e2_[1]),
                                                                       (None, reach2 + 50 * inside_), (reach2, None), (e2_[1], e2_[1] + inside_), (None, e2_[0] - inside_))]
        with answered.recording() as looked_:
            ends_ = [held_end(ds_c, n_s, hour, t0_, t1_) for n_s, t0_, t1_ in asks_]
        rows_e = [held_rows(ds_c, n_s, hour, t0_, t1_, EVERY_PART) for n_s, t0_, t1_ in asks_]
        want_e = [far(*q_) for q_ in asks_]

        class NoCell:                                                           # a cube whose cells may not be read
            def __getitem__(self, at_):
                raise AssertionError("a cell read")
        bare_ = {"matrix": {"size": kept_size, "cube": NoCell(), "row": {"A": 0}, "starts": np.array([s0u, s1u]), "ends": np.array([e0u, e1u])}}
        chk("HOW FAR THE WORLD ANSWERS A STRETCH IS ONE RULE: held_end and held_rows say the end by hand for a stretch open, cut by its end, by an end inside a slot, by the cube's reach, begun at the "
            "reach, holding no slot's end, and a name not laid; the look reads no cell and is in nobody's record",
            ends_ == [None if r_ is None else r_[1] for r_ in rows_e] == want_e and want_e.count(None) == 11 + 3 and looked_.snapshot() == ({}, {}, {}, frozenset())
            and held_end(bare_, "A", kept_size, None, None) == int(e1u) and held_end(bare_, "A", kept_size, None, int(e1u) - 1) == int(e0u) and held_end(bare_, "B", kept_size, None, None) is None,
            (ends_, [None if r_ is None else r_[1] for r_ in rows_e], want_e, looked_.snapshot()))
        pinned_was = XT._PINNED                                                 # A CUBE IS READ AS OF NOW: an instance pinned at the first reach, the cube laid a day past it
        XT._PINNED = str(reach1 // 1_000_000)
        _CUBES.clear()
        try:
            Cp = cube_of(hour)
            hp = held_rows(ds_c, "A", hour, a0c, None, EVERY_PART)
            past = cube_slots(Cp, np.asarray(C2["starts"][:np.searchsorted(C2["ends"], reach2, side="right")]), np.asarray(C2["ends"][:np.searchsorted(C2["ends"], reach2, side="right")]), reach2)
            lt_p = laid_through(ds_c, hour)
        finally:
            XT._PINNED = pinned_was
            _CUBES.clear()
        chk("A CUBE IS READ AS OF NOW: an instance pinned at a moment the cube has been laid past reads it through that moment - its reach, how far the world holds, the candles it holds "
            "(none of the later day's) and a stretch through the later reach (not the cube's to answer); unpinned, the whole reach again",
            Cp["reach"] == reach1 and lt_p == reach1 and hp is not None and hp[1] == reach1 and int(hp[0]["end"].max()) <= reach1 and past is None and laid_through(ds_c, hour) == reach2 > reach1,
            (XT.wall(Cp["reach"]), XT.wall(lt_p), hp and XT.wall(hp[1]), past is None, XT.wall(laid_through(ds_c, hour))))
        V_old = matrix(ds_c, "full", 0.0, hour, a0c, reach1, EVERY_PART, ids=["A", "B"])

        def digests_true(C_):                                                   # every laid row's digest through the reach: what its cells say, by the mix alone
            j_ = int(np.searchsorted(C_["ends"], C_["reach"], side="right"))
            rows_ = [C_["row"][t_] for t_ in C_["names"] if t_ in C_["laid"]]
            return np.array_equal(np.asarray(C_["digests"])[rows_, j_ - 1], _digests(np.asarray(C_["cube"])[rows_, :j_], C_["starts"][:j_], FIELDS)[:, -1]) and j_ > 0
        id_kk = read_ids(V2, kk)
        chk("THE DIGESTS ARE LAID WITH THE CELLS AND CONTINUED WITH THEM: through the new reach each laid row's digest is what its cells say; the identity through the second day stands after the third landed; "
            "read from the digests and hashed from a view's cells it is one number",
            digests_true(C2) and np.array_equal(read_ids(V_old, kk), id_kk) and np.array_equal(id_kk, _digests(np.stack([V2.vals(f_, 0, kk, masked=False) for f_ in FIELDS], axis=2), V2.starts[:kk], FIELDS)[:, -1])
            and not (read_ids(V2, V2.m) == id_kk).all(), (kk, V2.m))
        # a correction of A's candles logged since: A laid again whole, B untouched
        over.update({("A", k_): 3.0 for k_ in range(4)})                  # no note of it anywhere: the store's candles of A moved
        n0 = len(asked_c)
        r3 = keep_cube(hour, log=lambda *_: None)
        V3 = matrix(ds_c, "full", 0.0, hour, a0c, reach2, EVERY_PART, ids=["A", "B"])
        chk("A CORRECTION LOGGED SINCE: A's row read again from the session it took again (the first here: 3.0 throughout, asked from the facts' start), B's cells as they were (1.0 then 2.0)",
            r3["why"] is None and r3["moved"] == 1 and r3["continued"] == 0 and [x[0] for x in asked_c[n0:] if x[0] != "L"] == ["A"] and asked_c[n0][1] == a0c
            and np.all(V3.vals("c", 0, V3.m)[0] == 3.0) and np.all(V3.vals("c", 0, kk)[1] == 1.0) and np.all(V3.vals("c", kk, V3.m)[1] == 2.0), (r3, asked_c[n0:]))
        chk("...A CORRECTION MOVES ITS NAME'S IDENTITY AND NO OTHER: A's digest through the second day moved with its cells, B's stands, and A's digests are what its new cells say",
            digests_true(cube_of(hour)) and (read_ids(V3, kk)[0] != id_kk[0]).all() and np.array_equal(read_ids(V3, kk)[1], id_kk[1]))
        in3 = as_built(reach1, ["A", "L"])
        chk("...AND THE CUBE'S ROW LAID AGAIN MOVES IT: A's identity beside L is what its new cells say, L's as it was",
            in3[1] and "A" not in in3[0] and (in3[2][0] != in1[2][0]).any() and np.array_equal(in3[2][1], in1[2][1]), (in3[0], in3[1]))
        # A REVISION IS NOT LOST TO A RESTART: a pass over two rewritten rows stopped after the first; the next pass still takes the second
        class _Stopped(Exception):
            pass
        over[("A", 1)], over[("B", 1)] = 3.5, 2.5
        rows_m, every_m, plain_m, n_m = [], G["JSON_EVERY"], _cn.rows, len(asked_c)
        G["JSON_EVERY"] = 0.0

        def stops_m(*a_, **k_):
            if len(rows_m) == 1:
                raise _Stopped()
            rows_m.append(a_[0])
            return plain_m(*a_, **k_)
        _cn.rows = stops_m
        stopped_m = False
        try:
            keep_cube(hour, log=lambda *_: None)
        except _Stopped:
            stopped_m = True
        finally:
            _cn.rows, G["JSON_EVERY"] = plain_m, every_m
        n_m2 = len(asked_c)
        r_m = keep_cube(hour, log=lambda *_: None)
        chk("A REVISION IS NOT LOST TO A RESTART: a pass stopped after the first of two rewritten rows, with a json written along the way; the next pass still reads the second again", stopped_m and "B" in [x[0] for x in asked_c[n_m2:]] and r_m["moved"] == 2, (stopped_m, asked_c[n_m:], r_m))
        # B's inputs change (a split): B laid again whole
        facts_c["securities"][1]["split_moments"] = [[int(ss4[1]), 2.0]]
        over.update({("B", k_): 3.0 for k_ in range(4)})
        r4 = keep_cube(hour, log=lambda *_: None)
        V4 = matrix(ds_c, "full", 0.0, hour, a0c, reach2, EVERY_PART, ids=["A", "B"])
        chk("B'S INPUTS MOVED (a split): B's row laid again whole (3.0 throughout), nothing else", r4["again"] == 1 and r4["continued"] == 0 and r4["laid"] == 0 and np.all(V4.vals("c", 0, V4.m)[1] == 3.0), r4)
        # a name joins the universes: a free row; L's candles arrive: laid
        names_c.append("N"); facts_c["securities"].append({"t": "N", "holder": True, "stretches": [["N", int(ss4[0]), int(se4[-1])]], "split_moments": [], "life": [0, None]})
        over.update({(t_, k_): 3.0 for t_ in ("L", "N") for k_ in range(4)})
        lacking.clear()
        r5 = keep_cube(hour, log=lambda *_: None)
        C5 = cube_of(hour)
        VN = matrix(ds_c, "full", 0.0, hour, a0c, reach2, EVERY_PART, ids=["A", "B", "L", "N"])
        chk("A NAME JOINS AND THE ARCHIVE CATCHES UP: N takes a free row and L is laid at last - the same file, four names whole, a view over all four",
            r5["laid"] == 2 and r5["lacking"] == 0 and C5["file"] == C1["file"] and C5["names"] == ["A", "B", "L", "N"] and set(C5["laid"]) == {"A", "B", "L", "N"} and VN.view and VN.ids == ["A", "B", "L", "N"]
            and np.all(VN.vals("c", 0, VN.m)[2:] == 3.0), (r5, C5["names"], sorted(C5["laid"]), VN.view))
        # the builder changed: a new file, the old one named no more
        jd = fileio.read_json(cube_json(hour)); jd["laid_from"] = {"code": "an older builder"}; fileio.write_json(cube_json(hour), jd)
        seen_files, every_was = [], G["JSON_EVERY"]
        G["JSON_EVERY"] = 0.0
        rows_plain = _cn.rows
        _cn.rows = lambda *a_, **k_: (seen_files.append(fileio.read_json(cube_json(hour))["file"]), rows_plain(*a_, **k_))[1]   # what the json names as each row is laid again
        try:
            r6 = keep_cube(hour, log=lambda *_: None)
        finally:
            _cn.rows, G["JSON_EVERY"] = rows_plain, every_was
        C6 = cube_of(hour)
        reach6 = int(np.searchsorted(C6["ends"], C6["reach"], side="right")) - 1
        VN6 = matrix(ds_c, "full", 0.0, hour, a0c, reach2, EVERY_PART, ids=["A", "B", "L", "N"])
        chk("A VIEW IS KEPT BY THE CUBE IT VIEWS (2026-11-06): the same ask on the same world once a new lay stands is a view of the new file, never the kept view of the old one (which would also hold the old file from its sweep)",
            VN6 is not VN and VN6.view and str(VN6._cube.filename).endswith(C6["file"]) and str(VN._cube.filename).endswith(C5["file"]), (VN6 is VN, getattr(VN6._cube, "filename", None)))
        # A LAY SURVIVES A RESTART: stopped after its first rows, started again; what it had finished is not read again
        class _Restart(Exception):
            pass
        jd = fileio.read_json(cube_json(hour)); was_file = jd["file"]; jd["laid_from"] = {"code": "an older builder"}; fileio.write_json(cube_json(hour), jd)
        cells_before, rows_seen, every_was, rows_plain = np.array(C6["cube"]), [], G["JSON_EVERY"], _cn.rows
        G["JSON_EVERY"] = 0.0

        def rows_stopping(*a_, **k_):
            if len(rows_seen) == 2:
                raise _Restart()
            rows_seen.append(a_[0])
            return rows_plain(*a_, **k_)
        _cn.rows = rows_stopping
        stopped = False
        try:
            keep_cube(hour, log=lambda *_: None)
        except _Restart:
            stopped = True
        finally:
            _cn.rows, G["JSON_EVERY"] = rows_plain, every_was
        _CUBES.clear()
        under_r = cube_json(hour).with_suffix(".laying.json")
        prog_r = fileio.read_json(under_r) if under_r.exists() else {"laid": {}, "file": None}
        served_r = fileio.read_json(cube_json(hour))["file"]
        chk("A LAY SURVIVES A RESTART: stopped after its first rows, the standing cube still served and how far the new file came written beside it, naming the rows it finished", stopped and served_r == was_file and sorted(prog_r["laid"]) == sorted(rows_seen[:len(prog_r["laid"])]) and len(prog_r["laid"]) >= 1 and prog_r["file"] != was_file, (stopped, served_r, prog_r["laid"], rows_seen))
        finished_r, rows_after = set(prog_r["laid"]), []
        _cn.rows = lambda *a_, **k_: (rows_after.append(a_[0]), rows_plain(*a_, **k_))[1]
        try:
            r_again = keep_cube(hour, log=lambda *_: None)
        finally:
            _cn.rows = rows_plain
        _CUBES.clear()
        C_r = cube_of(hour)
        chk("...STARTED AGAIN IT CONTINUES: the same new file, only the rows it had not finished read, the cells and digests what a whole lay's are, the progress gone, the old file no longer named",
            C_r["file"] == prog_r["file"] and not (set(rows_after) & finished_r) and set(rows_after) | finished_r == set(C_r["laid"]) and np.array_equal(np.array(C_r["cube"])[[C_r["row"][t_] for t_ in C6["names"]]], cells_before[[C6["row"][t_] for t_ in C6["names"]]], equal_nan=True) and digests_true(C_r) and not under_r.exists() and r_again["why"] == "the builder changed",
            (r_again, rows_after, finished_r))
        jd = fileio.read_json(cube_json(hour)); jd["laid_from"] = {"code": "an older builder"}; fileio.write_json(cube_json(hour), jd)
        fileio.write_json(under_r, {"laid_from": {"code": "a lay of other code"}, "starts": [], "ends": [], "file": "gone.bin", "names": [], "shape": [1, 1, 1], "laid": {}, "read_from": 0})
        r_new = keep_cube(hour, log=lambda *_: None)
        chk("...progress of other code is no progress: a new lay", r_new["laid"] == len(C_r["names"]) and not under_r.exists(), r_new)
        _CUBES.clear()
        C6 = cube_of(hour)
        reach6 = int(np.searchsorted(C6["ends"], C6["reach"], side="right")) - 1
        chk("...A CUBE LAID AGAIN OVER THE SAME CANDLES HAS THE SAME IDENTITIES: a new file, every row's digest through the reach unchanged, so a derivation kept by them outlives the lay",
            digests_true(C6) and C6["file"] != C5["file"] and np.array_equal(np.asarray(C6["digests"])[[C6["row"][t_] for t_ in C5["names"]], reach6], np.asarray(C5["digests"])[[C5["row"][t_] for t_ in C5["names"]], reach6]))
        chk("THE BUILDER CHANGED: laid anew into a new file (every name whole again), the json naming it - and THE OLD CUBE SERVED UNTIL THE NEW ONE HELD EVERY NAME IT HAD: the json named the old file "
            "while each of the four was laid again (written only once all four stood)",
            r6["why"] == "the builder changed" and r6["laid"] == 4 and C6["file"] != C1["file"] and (size_folder(hour) / C6["file"]).exists()
            and len(seen_files) == 4 and all(f_ == C5["file"] for f_ in seen_files), (r6, C6["file"], seen_files))
        two = XT.size_named(2, "hour")
        W_named = matrix(ds_c, "full", 0.0, two, a0c, reach2, EVERY_PART, ids=["A"])
        named_marked = two in WANTS
        W = matrix(ds_c, "full", 0.0, two, a0c, reach2, EVERY_PART)
        chk("A READ FOR NAMED IDS ASKS FOR NO CUBE: it needs those names' candles, not the universe", not W_named.view and not named_marked, named_marked)
        chk("A SIZE WITH NO CUBE: built through the accessor, and marked wanted for the data refresh (the marker beside where its cube will be)",
            not W.view and two in WANTS and not size_folder(two).exists() and cube_of(two) is None, (W.view, dict(WANTS)))
        three = XT.size_named(3, "hour")
        frozen_was = XT.frozen
        XT.frozen = lambda: True
        try:
            W3 = matrix(ds_c, "full", 0.0, three, a0c, reach2, EVERY_PART, ids=["A"])
        finally:
            XT.frozen = frozen_was
        settled_c[0] = day_start[3]
        W4 = matrix(ds_c, "full", 0.0, three, day_start[3], day_end[3], EVERY_PART, ids=["A"])        # the day under way: built for the ask, no want
        W5 = matrix(ds_c, "full", 0.0, three, day_end[2], day_start[3], EVERY_PART, ids=["A"])        # between one day's end and the next's start: no slot begins - nothing to want
        chk("A WANT IS A READER'S, FOR A SETTLED STRETCH WITH SLOTS: a proving server (the frozen world) marks nothing, the candles under way built for an ask mark nothing, "
            "and a stretch no slot begins in marks nothing",
            not W3.view and not W4.view and W5.m == 0 and three not in WANTS, sorted(p_.name for p_ in size_folder(three).iterdir()) if size_folder(three).exists() else "no folder")
        W6 = matrix(ds_c, "full", 0.0, "1D", int(se4[1]), int(se4[1]), EVERY_PART, ids=["A"])       # [t, t) at a kept day's end: the kept size, the end a boundary - the view branch
        W7 = matrix(ds_c, "full", 0.0, "1D", int(se4[1]), int(ss4[2]), EVERY_PART, ids=["A"])       # from one kept day's end to the next's start: no slot begins in it
        chk("AN EMPTY STRETCH IS AN EMPTY MATRIX (2026-11-03): a stretch [t, t) at a kept day's end, and one from that end to the next day's start, are views of no slot "
            "(the view's slice had been forced to a day: at the first instant after the final candle the facts table held that candle twice)",
            W6.view and W6.m == 0 and W6.member.shape == (1, 0) and W7.view and W7.m == 0 and W7.member.shape == (1, 0), (W6.m, W6.view, W6.member.shape, W7.m, W7.view))
    finally:
        _cn.rows, _cn.read_reading, _cn.reading, _cn.reading_moved, _cn.reached_through, _cn.live_ahead, _cn.known_by, _dq2._load, G["load_facts"], G["universe_names"], G["WORLD"] = saved
        G["_hold_facts"] = hold_was
        _CUBES.clear(); WANTS.clear(); _KEPT.clear()
    # THE CUBE READS A SECURITY'S LABELS AS THE WORLD DOES (2026-11-10: a life that ended ends its labels, and the build's own world - the cube's inputs
    # alone - did not carry the life: every refresh build failed 'life' from 10:04 to the fix, the matrix kept on older facts): a living holder and one
    # whose life ended, their labels over a stretch past that end, read through the build's world (identity_of(cube_inputs)) and the loaded world alike
    import candles as _cnl
    import dataset_query as dq
    span_ = (int(XT.et("2024-03-04", "00:00")), int(XT.et("2024-03-09", "00:00")))
    sec_ = lambda t_, end_: {"t": t_, "holder": True, "stretches": [[t_, span_[0], end_ or span_[1]]], "split_moments": [], "life": [span_[0], end_]}
    facts_l = {"span": list(span_), "securities": [sec_("LIVE", None), sec_("GONE", int(XT.et("2024-03-06", "00:00")))]}
    loaded_l = {"by_t": {f_["t"]: dict(f_, **dq._names(f_["stretches"], f_["split_moments"])) for f_ in facts_l["securities"]}}
    try:
        ident_l = dq.identity_of(cube_inputs(facts_l))
        via = {t_: (_cnl.label_stretches(t_, "2024-03-04", "2024-03-08", ident_l), _cnl.label_stretches(t_, "2024-03-07", "2024-03-08", ident_l)) for t_ in ("LIVE", "GONE")}
    except Exception as ex_:
        via = "%s: %s" % (type(ex_).__name__, ex_)
    as_loaded = {t_: (_cnl.label_stretches(t_, "2024-03-04", "2024-03-08", loaded_l), _cnl.label_stretches(t_, "2024-03-07", "2024-03-08", loaded_l)) for t_ in ("LIVE", "GONE")}
    chk("THE CUBE READS A SECURITY'S LABELS AS THE WORLD DOES: a living holder and one whose life ended, read through the build's own world (the cube's inputs alone) "
        "and the loaded world - the same labels, the ended one's none past its end", via == as_loaded and as_loaded["GONE"][1] == [] and as_loaded["LIVE"][1] != [], (via, as_loaded))
    _one_version_selftest(chk)
    _relaid_selftest(chk)
    _reading_selftest(chk)
    _look_selftest(chk)
    _identity_selftest(chk)
    _feed_asked_selftest(chk)                               # THE FEED IS ASKED FOR WHAT THE WORLD DOES NOT HOLD
    _feed_unseen_selftest(chk)                              # ...AND ONLY FOR MOMENTS THE READ TAKES THAT NO ANSWER HAS SEEN
    g_ = np.array([[True, True, True, False], [True, True, True, True]])
    r_ = np.array([[1.0, np.nan, 2.0, 3.0], [np.nan, 5.0, np.nan, 6.0]])
    chk("WHO A CALCULATION COUNTS (counted, the one owner): in the group by its own rule AND with information at the slot - a gap, before a first candle and after leaving the group are one case, never counted as unchanged",
        counted(g_, r_).tolist() == [[True, False, True, False], [False, True, False, True]], counted(g_, r_).tolist())
    _newest_selftest(chk)
    _built_from_selftest(chk)
    _no_world_selftest(chk)
    _location_selftest(chk)
    _clock_selftest(chk)
    _one_home_selftest(chk)
    _cube_order_selftest(chk)
    _members_unread_selftest(chk)
    return not fails


if __name__ == "__main__":
    if "--selftest" in sys.argv:
        # THE SELFTEST RUNS IN THE ONE MODULE EVERY READER IMPORTS: run as a script this file is `__main__`, a second copy beside the
        # `world` the accessor and every other module import, so a rig setting state here would leave theirs untouched; the entry hands
        # the whole selftest to that module, and no rig has two copies to keep in step
        import world as one_
        ok = one_._rig_selftest()
        if one_.facts_path().exists():
            ok = one_._provenance_selftest() and ok
        else:
            print("SKIP  the facts' provenance: no facts built on this machine yet")
        print("RESULT:", "ALL PASS" if ok else "FAIL")
        sys.exit(0 if ok else 1)
    import ingest
    try:
        print(build())
    except ingest.StoreIncomplete as e:
        print(f"REFUSED: {e}", file=sys.stderr)
        sys.exit(2)
