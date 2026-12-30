"""THE DATASET'S READS OVER THE WORLD MATRIX (2026-10-12, the world program's step 1 - library/world.py): the securities' facts by
moment and the matrix of the world set at one size, read by every consumer of the old per-day dataset through the same functions until
steps 2-6 move them to (set, size, stretch) asks. The record view a caller gets (`recs`) keeps its shape - first / last the slot indexes of
the matrix, labels and splits as dates derived from the facts' moments, earn as moments - and every cell comes from the matrix: float64,
the one accessor's numbers (real units, every known split applied). Every universe is a FILTER computed here, at query time, and cached;
the caches start afresh when the matrix changes. The browser is a pure consumer: it asks for a universe's membership, never a price array.

THE WORLD AS IT STOOD AT A MOMENT (model the world, then make wrong impossible; a moment, handed
down as A VALUE): world_at(t) is the world as known at the moment t - the sessions CLOSED by t (a trading day's facts are
known at its close), a security listed later does not exist, each record's cells end there, only the splits, ticker labels and earnings
releases known by then apply - a cell is put back in the units of that moment by dividing out the splits after it - and the
one-tile-per-issuer choice is made from what had traded by then. It is HANDED DOWN as a value by the reader that owns the moment (a
structure from its own b, a recipe from its own as_of) to everything it reads: the matrix, the measures, the membership. Nothing below
the edges obtains a world by itself, so a fact derived at t cannot have seen what came after - not checked, impossible. (Until 2026-10-26
an ambient block switched what _load() returned; a structure built outside the block and the same structure built inside it were two
trees, and a circle's chart drew another circle's line.) The facts the store holds without a date (shares, the GICS sector, the latest
EPS) are today's. Each world keeps its own caches.

Wire format of a slice: [uint32 manifest-length][manifest JSON][concatenated float64 bins], universe-masked.
"""

import bisect
from collections.abc import Mapping
import fileio
import json
import sys
import threading
import time
from memo import Memo
from pathlib import Path

import env                                               # before any native library: OpenBLAS reads its thread count as it loads (env.py)
import numpy as np
import pandas as pd

import dataset_meta as _dm

import exchange_time as XT
import world as _world

HERE = Path(__file__).resolve().parent
SET = _world.SET                                   # the world set: every security the store holds (world.py)
SIZE = "1D"                                        # THE SIZE THE DATASET'S READS ARE SERVED AT until steps 2-6 ask by size (the matrix exists at every size; this module's callers still think in its slots)
FIELD = {"px": "c", "o": "o", "h": "h", "l": "l", "vol": "v", "vw": "vw"}   # the dataset's field names over the matrix's columns (vol in millions of shares, the one unit the readers hold)

LOOK = 63          # trailing sessions for the dollar-volume median
MIN_OBS = 30       # need this many observed sessions to judge liquidity

_ds = {"mtime": None}
_LOAD_LOCK = threading.Lock()                      # one load of the world at a time in this process (_load_full)
_WORLDS = Memo(6)                                  # (dataset mtime, moment) -> the world as of that moment (a few kept; memo.py: the request threads share it)


def listed(m, names):
    """The lists in the code (the macro instruments, the world's wrappers and exclusions) name securities by the tickers they carry
    today: a security is on one while it HOLDS a ticker in it (2026-10-08 - a record's key is its permanent id)."""
    return bool(m.get("holder")) and m.get("label") in names


def macro_family(m):
    """The macro family of a security (MACRO_FAMILY: GLD metals, TLT rates ..), None for every other."""
    return MACRO_FAMILY.get(m.get("label")) if m.get("holder") else None


def _cache(ds, name):
    """A world's own cache (slices, masks, membership answers): a rebuilt dataset or a world as of another close starts empty."""
    return ds.setdefault("_" + name, {})

WORLD_WRAPPERS = {"BIL", "SHY", "IEF", "TLT", "TIP", "LQD", "HYG", "FXY", "FXE", "FXB", "IBIT"}   # rates ladder + credit + currencies + spot BTC: atoms by necessity (world_hierarchy.md)
WORLD_EXCLUDE = {"DBA", "DBB", "DBC", "PDBC", "IAU"}   # multi-asset baskets + the duplicate gold trust: the aggregate must FORM, never be imported
SECTOR_FUNDS = {"XLK": "technology", "XLV": "health care", "XLF": "financials", "XLY": "consumer discretionary", "XLC": "communication services", "XLI": "industrials", "XLP": "consumer staples", "XLE": "energy", "XLU": "utilities", "XLRE": "real estate", "XLB": "materials"}   # the eleven Select Sector funds, each one sector of the S&P 500 and its words (the sector stack reads them, 2026-11-05): a name match would also catch their leveraged and income cousins
MACRO_FAMILY = {                                   # the macro atoms' FAMILIES (the reference assets read at a glance) — ink on the co-move pane, never a clustering input; the roster is exactly WORLD_WRAPPERS + the single-asset commodity ETVs
    "BIL": "rates", "SHY": "rates", "IEF": "rates", "TLT": "rates", "TIP": "rates",
    "LQD": "credit", "HYG": "credit",
    "FXE": "fx", "FXY": "fx", "FXB": "fx",
    "IBIT": "crypto",
    "GLD": "metals", "SLV": "metals", "PPLT": "metals", "PALL": "metals", "CPER": "metals",
    "USO": "energy", "BNO": "energy", "UGA": "energy", "UNG": "energy",
    "CORN": "agri", "WEAT": "agri", "SOYB": "agri", "CANE": "agri",
}
META_KEYS = ("t", "label", "holder", "name", "sector", "sector_src", "gics", "sic", "cik", "issuer_primary", "type", "kind", "shares", "class_shares", "eps", "earn", "first", "last")   # a record's METADATA: the identity facts the browser keeps (no arrays; sector is the derived label + its provenance; no market cap — computed per day)


def _load():
    """THE WORLD AS IT STANDS: the whole dataset, every fact the store holds now. A reader that needs the world as known at a moment asks
    world_at(t) and hands what it is given to everything it reads (a fact is derived where it is born, never handed
    in by the room it is called from - the ambient as-of block that once switched this call is gone). THE INSTANCE'S MOMENT BOUNDS EVERY
    READ: the matrix is loaded through now (world.held_through), and when the world laid slots that ended after now - an instance whose
    clock stands before the world's last candle, or that knows a split after now - the world as it stands IS the world as of now
    (world_at(now)): its records' facts known by then, a split after it divided out. On the machine's own clock nothing laid ended after now, and this is the whole world."""
    full = _load_full()
    if full["matrix"] is not None and (full["matrix"]["cut"] or _unit_factors(full) is not None):
        return _world_as_of(full, XT.now_ns())
    return full


def _unit_factors(full):
    """The kept cube's units at now (world.Units): each row's factor, None when every row's is 1.0 (every split the facts know is known)."""
    U = full["matrix"].get("units") if full["matrix"] is not None else None
    return None if U is None else U.factors()


def world_at(t):
    """THE WORLD AS KNOWN AT THE MOMENT t (nanoseconds): the sessions closed by t and the facts known by then (see the module head) - a
    value, derived by whoever owns the moment and handed down; cached per moment. A moment at or after this instance's now is its now,
    and the world as known at now is the world as it stands (_load): nothing known after now exists here, whatever moment is asked, and
    every ask past now - a forward window's end on a moving clock - is the one world, never a view made anew per ask."""
    if int(t) >= XT.now_ns():
        return _load()
    return _world_as_of(_load_full(), int(t))


def _slot_closes(full):
    """THE MOMENT EACH SLOT'S FACTS ARE KNOWN: the session close of each kept trading day (a moment per slot), computed once per world."""
    cache = _cache(full, "slot_closes")
    if "v" not in cache:
        cache["v"] = XT.closes_at(XT.Calendar.xnys(), full["matrix"]["starts"])   # the calendar's own answer: the close of the session each slot lies in
    return cache["v"]


def _index_of(recs):
    """{ticker: [(from, to, id)]} - every stretch a record carried each ticker (its labels, as the calendar's dates)."""
    idx = {}
    for m in recs:
        for lab, a, b in m.get("labels") or []:
            idx.setdefault(lab, []).append((a, b, m["t"]))
    return idx


def _carried(idx, sid):
    """THE SECURITY AN ID T@D NAMES (identity.permanent_id): the one whose labels show T on D, in the index `idx`; None when no security
    carried T that day, or `sid` is no T@D."""
    ticker, at, date = str(sid).partition("@")
    if not at:
        return None
    return next((t for a, b, t in idx.get(ticker, ()) if a <= date <= b), None)


def own_id(name, ds=None):
    """A KEPT NAME'S SECURITY, UNDER ITS RECORD'S ID - THE ONE PLACE A NAME KEPT OUTSIDE THE WORLD BECOMES AN ID INSIDE IT. Outside, an id
    is a name (an ask's parameter, the watchlist, a saved list or recipe, a book's list, what the page remembers): the security that
    carried T on D, whatever the ledger made of the boundaries around it since. Inside, a security has one id, its record's, and every
    reader keys by it. So: a record's id is itself; any other value of an id's form (identity.ID_FORM, whole) is the record whose labels
    show T on D (_carried); None when no security carried T that day, or the value is no id. Asked of the world `ds` (a door asks today's:
    an id is today's name for a security). Asked only where a reader reads a value as a security (the doors)."""
    ds = ds or _load()
    if name in ds["by_t"]:
        return name
    if not isinstance(name, str) or not _idn().ID_FORM.fullmatch(name):
        return None
    return _carried(_label_index(ds), name)


def own_name(name):
    """A VALUE AT A SECURITY'S PLACE (a door's: an ask's security parameter, a list's member, a watched line, a book's list, the page's
    kept pick): its record's id when it is a kept id of a security (own_id), else as written - a ticker, a group's line, an id nobody
    carried (its reader refuses it in words). A machine with no world yet holds no record: as written."""
    if not isinstance(name, str) or not _idn().ID_FORM.fullmatch(name):
        return name
    try:
        return own_id(name) or name
    except _world.NoWorldYet:
        return name


def owned_line(text, ds=None):
    """A LINE'S SUBJECTS UNDER THEIR RECORDS' IDS: every id after the language's ~s (identity.LINE_SUBJECT) in a line's text, as own_id
    names it - the language's door (indicators.resolve, and a rule's lines in rules._loaded), so a line kept under an id its security no
    longer stands under is the line on the record. Nothing else in the text is read. A line is asked again and again (every spec read
    passes here), so its answer is kept with the world that gave it. No world yet: as written."""
    found = {m.group(1) for m in _idn().LINE_SUBJECT.finditer(text)}
    if not found:
        return text
    held = ds is None
    if held:
        hit = _ds.get("_owned", {}).get(text)                    # answered already against the world this process holds
        if hit is not None:
            return hit
        try:
            ds = _load()
        except _world.NoWorldYet:
            return text
    kept = _cache(ds, "owned")
    if text not in kept:
        swap = {sid: got for sid in found for got in (own_id(sid, ds),) if got is not None and got != sid}
        kept[text] = _idn().LINE_SUBJECT.sub(lambda m: "~s" + swap.get(m.group(1), m.group(1)), text) if swap else text
    if held and (ds is _ds or ds.get("_full") is _ds):            # the world this process holds, or its view at now: the next read of this line asks no file's version
        _cache(_ds, "owned")[text] = kept[text]
    return kept[text]


def watched(path=None):
    """THE WATCHLIST'S SECURITIES (watchlist.txt: names kept outside the world): each line's security under its record's id (own_name), once,
    in the list's order; a line no security carried, as written - its chip says so and its click is refused in words. The world's one
    reading of the list: the page's reply and the dataset's extras."""
    import watchlist as _wl
    return list(dict.fromkeys(own_name(n) for n in _wl.names(path)))


def _idn():
    import identity
    return identity


_CUT_KEYS = frozenset(("last", "unadjust", "split_moments", "splits", "shares", "class_shares", "eps", "stretches", "labels", "label", "earn", "sp"))
_VIEW_KEYS = ("unadjust", "issuer_primary")                 # THE FIELDS THE MOMENT GIVES EVERY RECORD AS OF IT (2026-10-29): listed by the view's record whether or not the record carries them itself - a loaded record carries issuer_primary, a rig's hand record may not; a reader enumerating the record sees the same fields either way


class RecordAsOf(Mapping):
    """A SECURITY'S RECORD AS KNOWN AT A MOMENT (2026-10-29): the one record, read through the moment - never a copy. The fields the
    moment changes are derived on first read and kept (last: the slots closed by the moment; the splits not yet in force divided out of
    the undated facts and recorded as unadjust; the labels, releases and index stretches cut at the moment); every other field is the
    record's own; issuer_primary is the world's choice as of the moment (_primaries). Read-only: a world as of a moment is a value."""
    __slots__ = ("_m", "_w", "_cut")

    def __init__(self, m, w):
        self._m, self._w, self._cut = m, w, None

    def _fields(self):
        if self._cut is None:
            m, w = self._m, self._w
            t, H = w["_t"], w["_H"]
            c = {"last": min(m["last"], H)}
            later = _world.units_after(m["split_moments"], t)    # the splits not yet in force at the moment (a split applies from its trading day's START): the one definition
            kept, keptl = [], []
            for sp, lab in zip(m["split_moments"], m["splits"]):
                if sp[0] < t:
                    kept.append(sp); keptl.append(list(lab))
            c["unadjust"], c["split_moments"], c["splits"] = later, kept, keptl
            if later != 1.0:
                for k in ("shares", "class_shares"):
                    if m.get(k) is not None:
                        c[k] = m[k] * later
                if m.get("eps") is not None:
                    c["eps"] = m["eps"] / later
            st = [[lab, a, min(b, t)] for lab, a, b in m["stretches"] if a < t]
            if st:
                c["stretches"] = st
                c["labels"] = [[lab, la, (lb if b <= t else w["_tlab"])] for (lab, a, b), (_l, la, lb) in zip(m["stretches"], m["labels"]) if a < t]
                c["label"] = st[-1][0]
            E = m["earn"]
            if E:
                es = _cache(w["_full"], "earn_sorted")
                flag = es.get(m["t"])
                if flag is None:
                    flag = es[m["t"]] = all(E[k] <= E[k + 1] for k in range(len(E) - 1))
                c["earn"] = E[:bisect.bisect_right(E, t)] if flag else [e for e in E if e <= t]
            else:
                c["earn"] = []
            c["sp"] = [[a, min(b, t)] for a, b in m["sp"] if a < t]
            self._cut = c
        return self._cut

    def __getitem__(self, k):
        if k in _CUT_KEYS:
            c = self._fields()
            return c[k] if k in c else self._m[k]
        if k == "issuer_primary":
            return _primaries(self._w).get(self._m["t"])
        return self._m[k]

    def __iter__(self):
        for k in self._m:
            yield k
        for k in _VIEW_KEYS:
            if k not in self._m:
                yield k

    def __len__(self):
        return len(self._m) + sum(1 for k in _VIEW_KEYS if k not in self._m)

    def __contains__(self, k):
        return k in self._m or k in _VIEW_KEYS


def _born_by(full, H):
    """The rows of the world's records listed by the slot H (first <= H), computed once per world per H."""
    cache = _cache(full, "born_by")
    hit = cache.get(H)
    if hit is None:
        firsts = cache.get("firsts")
        if firsts is None:
            firsts = cache["firsts"] = np.array([m["first"] for m in full["recs"]], dtype=np.int64)
        hit = cache[H] = np.nonzero(firsts <= H)[0]
    return hit


def _primaries(w):
    """THE ONE-TILE-PER-ISSUER CHOICE AS OF THE MOMENT: among an issuer's listings known by then, the most traded by then (the cells
    up to the moment, in its units - dataset_meta.issuer_primaries); made on the first ask of a record's issuer_primary and kept with
    the world."""
    p = w.get("_prim")
    if p is None:
        liq = {}
        recs = w["recs"]
        for cik, ms in _dm.issuer_groups(recs).items():
            for m in ms:
                px = series(w, m, "px"); vol = series(w, m, "vol")
                ok = ~np.isnan(px) & ~np.isnan(vol)
                liq[m["t"]] = float(np.sum(px[ok] * vol[ok])) if ok.any() else 0.0
        p = w["_prim"] = _dm.issuer_primaries(recs, liq)
    return p


def _view(full, t):
    """THE WORLD AS OF THE MOMENT t AS A VIEW (what is seen is what is expected): the one world read through the
    moment. Its slots are those closed by t (a trading day's facts are known at its close); its records are the one world's listed by
    then, each read through the moment (RecordAsOf); its membership is the one world's, truncated (world.members_of); its caches are its
    own. Nothing is copied record by record: a walk over every slot of the cut pays milliseconds a moment, not a fifth of a second (the
    cut as a copy, _cut_as_before, stays in the rig as the proof the two are one world). Its membership has the world's own width, the
    slots closed by the moment, as its calendar does (the copy's carried the whole matrix's width, False past the moment: no reader
    indexes a world as of a moment past its last close - a window ends at a candle ended by the moment)."""
    mx = full["matrix"]
    if mx is None:
        raise ValueError("the world matrix is not built yet: no world as of a moment")
    H = int(np.searchsorted(_slot_closes(full), t, side="right")) - 1   # THE SESSIONS CLOSED BY t (2026-10-26): a trading day's facts are known at its close, not at its slot's end (midnight)
    if H < 0:
        raise ValueError("no session closed by %s: the world holds nothing as of then" % XT.wall(t))
    born = _born_by(full, H)
    w = {k: v for k, v in full.items() if not k.startswith("_")}   # no cache of the whole world carries over
    for k in ("dates", "ends"):                              # the slots closed by the moment, and their labels
        w[k] = full[k][:H + 1]
    w.update(mtime=(full["mtime"], "as of", int(t)), as_of=int(t), _full=full, _H=H, _t=int(t), _tlab=XT.Calendar.xnys().session_of(int(t) - 1)[0], _born=born)   # _tlab: the day an open stretch is cut at, by the calendar's one rule (as as_of's own cut below)
    recs = [RecordAsOf(full["recs"][i], w) for i in born]
    w["recs"] = recs
    w["by_t"] = {r._m["t"]: r for r in recs}
    return w


def _world_as_of(full, date):
    key = (full["mtime"], date)
    w = _WORLDS.get(key)
    if w is not None:
        return w
    return _WORLDS.put(key, _view(full, date))


def _cells(ds, m, name):
    """A record's cells of the dataset field `name` over its window [first..last] - the matrix's column (NaN none), the one accessor's
    numbers: real units, every split known at this instance's now applied - asked of the world, which alone reads a cube's cells (world.record_cells)."""
    mx = ds["matrix"]
    if mx is None or m.get("row") is None:
        raise RuntimeError("the world matrix is not built yet: no cells to read")
    return _world.record_cells(mx, m["row"], m["first"], m["last"], FIELD[name])


def _unadjust_of(ds, m):
    """What a record's cells, as they leave the cube (in the units known at now), are still divided by in a world as of a moment before
    now: the splits between that moment and now (the record's unadjust - the splits after its moment - over those after now)."""
    un = m.get("unadjust", 1.0)
    if un == 1.0:
        return un
    mx = ds["matrix"]
    f = None if mx.get("units") is None else mx["units"].of([m["row"]])
    return un if f is None else un / float(f[0])


PRICE_FIELDS = ("px", "o", "h", "l", "vw")


def _record(f, mx):
    """A security's RECORD VIEW from its facts (world.facts) and its row of the matrix `mx` (None while the matrix is not built): the
    facts as they are, plus - for the readers still thinking in the matrix's slots - first / last (slot indexes), labels and splits as
    dates derived from the moments, label (the ticker carried last) and row (its row of the cells)."""
    m = dict(f)
    m.update(_names(f["stretches"], f["split_moments"]))
    m["earn"] = list(f["earn"])
    if mx is not None and f["t"] in mx["row"]:
        r = mx["row"][f["t"]]
        m["row"], m["first"], m["last"] = r, int(mx["first"][r]), int(mx["last"][r])
    else:
        m["row"] = None
        m["first"], m["last"] = 0, -1                            # no cells yet: a window of nothing
    return m


def _names(stretches, split_moments):
    """The views a read of a security's candles takes from its identity: labels (each ticker it carried, from and to as the calendar's
    dates), label (the ticker carried last), splits (as the calendar's dates)."""
    cal = XT.Calendar.xnys()
    return {"labels": [[lab, XT.label_at(cal, a), XT.label_at(cal, b - 1)] for lab, a, b in stretches], "label": stretches[-1][0],
            "splits": [[XT.label_at(cal, t), fac] for t, fac in split_moments]}


def identity_of(inputs):
    """THE WORLD A CUBE'S INPUTS MAKE (2026-10-16; 2026-10-19 its inputs alone): each security's record by its id, built from
    world.cube_inputs and nothing else - its tickers over time, whether it holds its ticker now, its splits, its life: what a read of its candles
    needs. The matrix build reads the store through it (world.build_matrix): a security listed since the loaded world was built (ACHP,
    first traded 2026-10-14) is known to it, and a read reaching for any other fact fails here instead of laying a cube whose key does not
    cover that fact."""
    return {"by_t": {t: dict({"t": t, "holder": holder, "stretches": stretches, "split_moments": split_moments, "life": life}, **_names(stretches, split_moments))
                     for t, holder, stretches, split_moments, life in inputs["securities"]}}


def _cut_as_before(full, t):
    """THE WORLD AS OF A MOMENT AS A COPY - the cut as it was until 2026-10-29, kept for the rig alone: the proof that the view
    (_view) is the same world, record for record. Its slots are those ended by t; a record's cells are put back in the units of that
    moment (divided by the splits after it), its labels and releases cut there; the one-tile-per-issuer choice made from what had traded
    by then."""
    mx = full["matrix"]
    if mx is None:
        raise ValueError("the world matrix is not built yet: no world as of a moment")
    H = int(np.searchsorted(_slot_closes(full), t, side="right")) - 1   # THE SESSIONS CLOSED BY t (2026-10-26): a trading day's facts are known at its close, not at its slot's end (midnight) - as of a session's close the world held everything but that session
    if H < 0:
        raise ValueError("no session closed by %s: the world holds nothing as of then" % XT.wall(t))
    t_lab = XT.Calendar.xnys().session_of(t - 1)[0]          # the day an open stretch is cut at, as a label - once per cut, not once per record (2026-10-29); the calendar's one rule (2026-11-11)
    es = _cache(full, "earn_sorted")                         # whether a record's releases are in order (checked once per record per world): cut by bisection then
    recs = []
    for m in full["recs"]:
        if m["first"] > H:
            continue                                         # listed later: it does not exist yet
        c = dict(m)
        c.pop("issuer_primary", None)
        c["last"] = min(m["last"], H)
        sm = m["split_moments"]
        later = 1.0                                          # the splits not yet in force at the moment (a split applies from its trading day's START - at the previous day's end, the same instant, it is not yet): the cells and the undated facts (shares, eps) are put back in the units of the moment
        if sm:
            kept, keptl = [], []
            for sp, lab in zip(sm, m["splits"]):             # the split's label is the record's own (_names), made once when the world loaded
                if sp[0] >= t:
                    later *= sp[1]
                else:
                    kept.append(sp); keptl.append(list(lab))
            c["split_moments"] = kept
            c["splits"] = keptl
        else:
            c["split_moments"] = []
            c["splits"] = []
        c["unadjust"] = later
        if later != 1.0:
            for k in ("shares", "class_shares"):
                if c.get(k) is not None:
                    c[k] = c[k] * later
            if c.get("eps") is not None:
                c["eps"] = c["eps"] / later
        st = [[lab, a, min(b, t)] for lab, a, b in m["stretches"] if a < t]
        if st:
            c["stretches"] = st
            c["labels"] = [[lab, la, (lb if b <= t else t_lab)] for (lab, a, b), (_l, la, lb) in zip(m["stretches"], m["labels"]) if a < t]   # a stretch's labels are the record's own; an open one ends at the moment
            c["label"] = st[-1][0]
        E = m["earn"]
        if E:
            flag = es.get(m["t"])
            if flag is None:
                flag = es[m["t"]] = all(E[k] <= E[k + 1] for k in range(len(E) - 1))
            c["earn"] = E[:bisect.bisect_right(E, t)] if flag else [e for e in E if e <= t]
        else:
            c["earn"] = []
        c["sp"] = [[a, min(b, t)] for a, b in m["sp"] if a < t]
        recs.append(c)
    world = {k: v for k, v in full.items() if not k.startswith("_")}   # no cache of the whole world carries over
    for k in ("dates", "ends"):                              # the slots ended by the moment, and their labels
        world[k] = full[k][:H + 1]
    world.update(mtime=(full["mtime"], "as of", int(t)), recs=recs, by_t={m["t"]: m for m in recs}, as_of=int(t))
    liq = {}
    for cik, ms in _dm.issuer_groups(recs).items():
        for m in ms:
            px = series(world, m, "px"); vol = series(world, m, "vol")
            ok = ~np.isnan(px) & ~np.isnan(vol)
            liq[m["t"]] = float(np.sum(px[ok] * vol[ok])) if ok.any() else 0.0
    prim = _dm.issuer_primaries(recs, liq)
    for m in recs:
        m["issuer_primary"] = prim.get(m["t"])
    return world


def _load_full():
    """Load (or reload on change) the world: the facts (world.load_facts) and the matrix of the world set at SIZE (world.load_matrix,
    memory-mapped). A change of either starts every cache afresh (each world keeps its own). Before the matrix is built (a cold machine,
    or the facts just rebuilt) the facts alone load: every identity read answers, a read of cells says the matrix is not built. ONE LOAD AT A
    TIME (2026-11-07, the calendar's lesson: callers arriving at once each built their own copy of a process-wide fact): a caller arriving
    during another's load waits for it, its cancel acting while it waits, and reads what that load made."""
    mt = _world.version(SIZE, SET)
    if _ds.get("mtime") == mt:
        return _ds
    import derivations as _dv
    while not _LOAD_LOCK.acquire(timeout=0.05):
        _dv.check()
    try:
        mt = _world.version(SIZE, SET)
        if _ds.get("mtime") == mt:                               # a load that ended while this caller waited made it
            return _ds
        return _loaded(mt)
    finally:
        _LOAD_LOCK.release()


def _loaded(mt):
    """The world at its version mt, loaded now (under _LOAD_LOCK)."""
    global _ds
    facts, mx = _world.load_world(SIZE, SET)                     # ONE VERSION (2026-10-14): the cube with the facts it was built from - a newer facts.json landing before its cube is the builder's business, never a reader's refusal
    import derivations as _dv                                    # a cancelled ask stops inside a cold load too (the gate's server: a cancel waited out the world's load, stamped seconds late)
    recs = []
    for i, f in enumerate(facts["securities"]):
        if i % 2000 == 0:
            _dv.check()
        recs.append(_record(f, mx))
    if mx is not None:
        recs = [m for m in recs if m["row"] is not None]         # a security with no candle in the matrix is not in the world's view (as the dataset left out a record with no priced day)
    for m in recs:                                               # the display sector is DERIVED here, at load, from the two stored facts (gics, sic) — never stored in the view
        m["sector"], m["sector_src"] = _dm.display_sector(m.get("gics"), m.get("sic"), m.get("kind"), macro_family(m))
    dates = [XT.Calendar.xnys().session_of(int(e) - 1)[0] for e in mx["ends"]] if mx is not None else []   # the slots' labels for the readers still thinking in them (the day each slot's last moment falls in, the calendar's one rule); none before the matrix is built
    fresh = dict(mtime=mt, matrix=mx, recs=recs, dates=dates, by_t={m["t"]: m for m in recs}, fields=list(FIELD), coverage=facts.get("coverage") or {},
                 ends=(mx["ends"] if mx is not None else None), built=facts["built"])
    liq = {}                                                     # TOTAL dollar volume over a listing's life — only for the multi-listing issuers (a few thousand records, once per world)
    if mx is not None:
        for cik, ms in _dm.issuer_groups(recs).items():
            for m in ms:
                px = series(fresh, m, "px"); vol = series(fresh, m, "vol")
                ok = ~np.isnan(px) & ~np.isnan(vol)
                liq[m["t"]] = float(np.sum(px[ok] * vol[ok])) if ok.any() else 0.0
    prim = _dm.issuer_primaries(recs, liq)                       # ONE tile per issuer: which listing carries the company's market cap (the others are classes of it)
    for m in recs:
        m["issuer_primary"] = prim.get(m["t"])
    _ds = fresh                                                  # ATOMIC swap: the old world stays whole for the readers mid-request
    return _ds


UNIVERSE_WORDS = {"sp500": "S&P 500", "sp500macro": "S&P 500 + macro", "world": "World", "sectorfunds": "the sector funds"}   # THE UNIVERSES' WORDS (2026-11-03: a line read 'its book runs on the lifelong clusters of sp500macro'): the server's lines say these; the page's dropdowns the same (a rig at the seam, the suite's S&P 500 + macro step)
UNIVERSES = ("sp500", "sp500macro", "world", "sectorfunds")        # THE TREEMAP'S UNIVERSES (2026-10-20 in rules; here since 2026-11-03, the one owner): the sets umask decides membership in - what a strategy trades, and the names the universes' cube holds at every size (world.universe_names)
FLOOR = 50e6                                       # THE UNIVERSE'S DOLLAR-VOLUME FLOOR (one constant, 2026-10-03): a name is a member on a day its trailing dollar volume clears it


def series(ds, m, field):
    """THE ONE READ OF A RECORD'S CELLS over its window [first..last] in real units (prices $, volume millions of shares), the
    security's splits applied as the one accessor applies them (the matrix's numbers), NaN where there is no candle. In a world as of a
    moment the cells are put back in that moment's units: divided by the splits after it (prices), multiplied (volume)."""
    out = np.array(_cells(ds, m, field), dtype=np.float64)
    if field == "vol":
        out = out / 1e6
    un = _unadjust_of(ds, m)
    if un != 1.0 and (field in PRICE_FIELDS or field == "vol"):
        out = out / un if field in PRICE_FIELDS else out * un
    return out


def value(ds, m, field, i):
    """One record's field at slot i - series' arithmetic for that one slot - or None outside its window / where there is no candle."""
    if i < m["first"] or i > m["last"]:
        return None
    x = float(_cells(ds, m, field)[i - m["first"]])
    if x != x:
        return None
    if field == "vol":
        x = x / 1e6
    un = _unadjust_of(ds, m)
    if un != 1.0 and (field in PRICE_FIELDS or field == "vol"):
        x = x / un if field in PRICE_FIELDS else x * un
    return x


def member_closes(ds, tickers, set_kind, floor):
    """{ticker: the close per calendar day (NaN where unpriced or out of the universe)} for a group's members, in record order -
    the universe mask per day (point in time). THE one member read of every group computation (the group index, the composite
    returns, the basket)."""
    return _member_prices(ds, tickers, set_kind, floor, "px")


def _member_prices(ds, tickers, set_kind, floor, field):
    D = len(ds["dates"])
    want = set(tickers)
    out = {}
    for m in ds["recs"]:
        if m["t"] not in want:
            continue
        px = np.full(D, np.nan)
        px[m["first"]:m["last"] + 1] = np.where(umask(ds, m, set_kind, floor), series(ds, m, field), np.nan)
        out[m["t"]] = px
    return out


def _expanded_mask(ds, m, floor):
    """Per-window uint8: 1 where the name clears the liquidity floor - THE RULE (unchanged since the dataset, a trading day its unit):
    the median of a trading day's dollars (its close x its shares) over the last LOOK trading days ended by the candle's end (none until
    MIN_OBS are in) >= floor. The same number at every candle size by construction - a trading day's shares are the sum of its candles',
    its close the last of them - world.floor_mask lays it over the matrix's slots; here the matrix is at SIZE, its slots the trading days."""
    px, vol = series(ds, m, "px"), series(ds, m, "vol")                 # $, millions of shares
    dv = px * vol * 1e6                                                 # dollars traded that day
    med = pd.Series(dv).rolling(LOOK, min_periods=MIN_OBS).median().to_numpy()
    return (med >= floor).astype(np.uint8)


def _sp_mask(ds, m):
    """Per-window bool: the slots whose start lies in one of the security's S&P membership stretches (moments)."""
    mx = ds["matrix"]
    st = mx["starts"][m["first"]:m["last"] + 1]
    out = np.zeros(len(st), dtype=bool)
    for a, b in m.get("sp") or []:
        out |= (st >= a) & (st < b)
    return out


def umask(ds, m, kind, floor):
    """Per-window boolean membership mask for one record in a universe — the ONE place universe
    membership is decided, shared by slice-serving AND the derivation layer so they can't drift."""
    if "_full" in ds:                                             # THE WORLD AS OF A MOMENT IS A VIEW (2026-10-29): a record's membership there is the one world's over its window, up to the slots closed by the moment (a day's membership, floor and type are facts of that day and before)
        return umask(ds["_full"], m._m, kind, floor)[:max(0, m["last"] - m["first"] + 1)]
    w = m["last"] - m["first"] + 1
    if kind == "full":
        return np.ones(w, dtype=bool)
    if kind == "sp500":
        return _sp_mask(ds, m)
    if kind == "sectorfunds":                                    # THE SECTOR FUNDS (for their pairs): a named family, each a member for its whole life
        return np.full(w, listed(m, SECTOR_FUNDS), dtype=bool)
    if kind == "sp500macro":                                     # S&P 500 + MACRO: the index's members on the day, plus the 24 macro instruments (MACRO_FAMILY) for their whole life - the small stock set with the world's reference assets beside it
        return np.ones(w, dtype=bool) if listed(m, MACRO_FAMILY) else _sp_mask(ds, m)
    # expanded = the "what's growing" cross-asset detector universe:
    #   - STOCKS (common stock, ADR): liquid — trailing-63d median $-vol >= floor. The floor is how
    #     ~24k listings sift down to the ones that matter; it is a STOCK rule.
    #   - COMMODITY ETFs: members over their whole life, by the curated fact kind == "commodity"
    #     (build_dataset's hand-picked set — grains, metals, energy — chosen to REPRESENT asset
    #     classes, exactly regardless of ETF liquidity). Gating them on the stock floor was a
    #     category error: CORN (~$6M/day), SOYB, CANE, CPER, DBB, UGA silently vanished from the
    #     cross-asset map the set exists for, and WEAT/PALL flickered in and out day by day.
    #   Leveraged / index / thematic ETFs (AAPU, ARKK, AGG, ...) are EXCLUDED: they have no honest
    #   eps, so they pollute the sector-median P/E (and every cross-sectional derivation).
    # This is the TYPE filter the curated static build applied, now living server-side in the ONE
    # umask so /universe slices and /derive pools can never diverge.
    #
    # MEMOIZED: this is the only costly membership path (a trailing-63d rolling-median $-volume), and
    # it is recomputed for all 24k records on every /universe slice AND every /derive pool-build. Left
    # uncached it dominates a cold expanded compute (~4.5s) — and that pool-build runs before the
    # instrumented progress loop, so the "computing" bar sits frozen through it. Cache per dataset
    # version (cleared in _load on mtime change) so the median is paid once, then reused as a dict hit.
    ck = (m["t"], float(floor), kind == "world")
    _mask_cache = _cache(ds, "masks")
    hit = _mask_cache.get(ck)
    if hit is not None:
        return hit
    if kind == "world":
        # THE WORLD UNIVERSE (world_hierarchy.md): the atoms of the measured
        # macro hierarchy. expanded's members (stocks on the floor + curated single-commodity ETVs)
        # PLUS the non-equity wrappers the type filter excluded (rates ladder, credit, currencies,
        # spot bitcoin — atoms by necessity: no finer US-listed decomposition exists), MINUS the
        # multi-asset baskets (a basket that averages away independent variation is
        # someone else's precomputed cut — the aggregate should FORM in the clustering, not be
        # imported; IAU is a duplicate wrapper of the same atom GLD).
        if listed(m, WORLD_EXCLUDE):
            mask = np.zeros(w, dtype=bool)
        elif listed(m, WORLD_WRAPPERS):
            mask = np.ones(w, dtype=bool)                          # curated whole-life membership, like the commodity set
        elif m.get("kind") == "commodity":
            mask = np.ones(w, dtype=bool)
        elif m.get("type") in ("CS", "ADRC"):
            mask = _expanded_mask(ds, m, floor).astype(bool)
        else:
            mask = np.zeros(w, dtype=bool)
        _mask_cache[ck] = mask
        return mask
    if m.get("kind") == "commodity":
        mask = np.ones(w, dtype=bool)                              # curated membership: the whole life the dataset holds
    elif m.get("type") in ("CS", "ADRC"):
        mask = _expanded_mask(ds, m, floor).astype(bool)          # stocks: the liquidity floor, per day
    else:
        mask = np.zeros(w, dtype=bool)
    _mask_cache[ck] = mask
    return mask


def _meta(m):
    """One record's metadata (identity facts only — never a price array): the browser's INSTR shape. The sector is
    the one derived at load (dataset_meta.display_sector), the same label the slice and the server's derivations hold; the earnings
    releases as moments in the browser's clock (epoch ms)."""
    d = {k: m.get(k) for k in META_KEYS}
    d["earn"] = [int(e) // 1_000_000 for e in (m.get("earn") or [])]
    return d


def _meta_moments(ds, m):
    """A record's metadata for the page: the identity facts, its life as moments (first = the start of its first kept trading day,
    last = the end of its last one, epoch ms; none without cells)."""
    mx = ds["matrix"]
    d = _meta(m)
    held = m.get("row") is not None and m["last"] >= m["first"]
    d["first"] = int(mx["starts"][m["first"]]) // 1_000_000 if held else None
    d["last"] = int(mx["ends"][m["last"]]) // 1_000_000 if held else None
    return d


def members(kind="sp500", floor=FLOOR, at=None, ds=None):
    """The universe's MEMBERSHIP as metadata JSON - the browser holds no price matrix, so this is what it boots on and asks as of a
    moment. at=None: every record in the universe on at least one trading day (the same list a slice carries) + the kept data's life
    ([a, b) in epoch ms: the first kept trading day's start to the last one's end - the stretch every pane's slider walks); at=<moment,
    nanoseconds>: the ids whose membership holds as of it - on the trading day begun before the moment (the day a measure ending there
    reads: a moment at a day's end names that day, one inside a day names it too). Cached per dataset.
    THE SET'S MEMBERSHIP IS ONE FACT (2026-11-09): read from world.members_of - kept on the machine, the one every matrix, strategy and
    subject reads - never worked out here again (the world set's walk of every record through the rule was 9-12 s of the worker at the
    first ask after each landing, 2026-11-07)."""
    import world as _world
    ds = ds or _load()
    mx = ds["matrix"]
    key = ("members", kind, float(floor), None if at is None else int(at))
    _members_cache = _cache(ds, "members")
    hit = _members_cache.get(key)
    if hit is not None:
        return hit
    inside = _world.members_of(ds, kind, floor)                    # records x kept trading days, in the order of ds["recs"]
    if at is None:
        out = {"set": kind, "life": [int(mx["starts"][0]) // 1_000_000, int(mx["ends"][-1]) // 1_000_000],
               "members": [_meta_moments(ds, ds["recs"][r]) for r in np.flatnonzero(inside.any(axis=1))]}
    else:
        at = int(at)
        i = int(np.searchsorted(mx["starts"], at, side="left")) - 1   # the last day BEGUN BEFORE the moment: between two trading days in a row one's end is the other's start, and it names the day that ended
        if i < 0 or i >= len(mx["starts"]):
            raise ValueError("the moment %s lies outside the kept trading days" % XT.wall(at))
        out = {"set": kind, "at": at // 1_000_000, "names": [ds["recs"][r]["t"] for r in np.flatnonzero(np.asarray(inside[:, i]))]}
    body = json.dumps(out).encode("utf-8")
    _members_cache[key] = body
    return body


def holder_of(ticker, ds=None):
    """THE SECURITY A TICKER NAMES TODAY (2026-10-08): the permanent id of the record that holds `ticker` - exactly, in the dataset's
    dash form (identity: the record that carried it last, it being its last ticker). THE EDGE FROM THE WORLD'S NAMES TO THE IDS: a
    benchmark the code names (SPY, QQQ, RSP), a symbol IBKR reports, a line a person wrote in the watchlist. None when no security holds
    it now - never another's."""
    ds = ds or _load()
    held = _cache(ds, "holders")
    if not held:
        held.update({m["label"]: m["t"] for m in ds["recs"] if m.get("holder")})
    return held.get(ticker)


def tickers_of(ids, ds=None):
    """THE TICKER EACH OF THESE SECURITIES IS SHOWN BY (2026-11-05, a saved list read back 'XLB@2018-01-02'): {id: its record's label}, None for an id the world does not hold. The edge from the ids a saved thing keeps to the words a person reads."""
    by_t = (ds or _load())["by_t"]
    return {t: by_t[t]["label"] if t in by_t else None for t in ids}


def ticker_now(m):
    """The ticker a security carries today - its label while it HOLDS it (identity: the record that carried it last); None once another
    security took it. THE EDGE FROM AN ID TO THE WORLD'S NAMES: what the facts keyed by ticker are read by - Polygon's live rows and the
    session under way, the reference store, IBKR's symbol."""
    return m["label"] if m.get("holder") else None


class NoSuchSecurity(LookupError):
    """A SECURITY THE WORLD DOES NOT HAVE UNDER THAT ID: refused in words, the one refusal. An id kept outside the world becomes its
    record's at the door (own_id); one that reaches a reader below it is said with the id its security stands under, never answered as
    that security by a reader that would key by the asked id."""

    def __init__(self, sid, ds=None):
        self.sid = sid
        now = own_id(sid, ds) if isinstance(sid, str) else None
        super().__init__("%s is now %s" % (sid, now) if now and now != sid else "%s is not in the world" % sid)


def ticker_on(sid, date, ds=None):
    """The ticker security `sid` carried on `date` (its labels); after the dataset's last session, the one it holds now (ticker_now);
    None when it carried none then. An unknown id is refused."""
    ds = ds or _load()
    m = ds["by_t"].get(sid)
    if m is None:
        raise NoSuchSecurity(sid, ds)
    for lab, a, b in m.get("labels") or []:
        if a <= date <= b:
            return lab
    if date > ds["dates"][-1]:
        return ticker_now(m)
    return None


def named_on(ticker, date, ds=None):
    """THE SECURITY A TICKER NAMED ON A DATE (2026-10-08): the permanent id of the security whose history shows `ticker` on `date`.
    The broker's words and the ledger's (a fill, a position, a pick) name a security by the ticker it carried that day - the ledger keeps
    them as said and every price read for them asks here. After the dataset's last session: the holder. None when no security carried
    the ticker then."""
    ds = ds or _load()
    for a, b, t in _label_index(ds).get(ticker, ()):
        if a <= date <= b:
            return t
    if date > ds["dates"][-1]:
        return holder_of(ticker, ds)
    return None


def _label_index(ds):
    """{ticker: [(from, to, id)]} - every stretch a security carried each ticker."""
    idx = _cache(ds, "label_index")
    if not idx:
        idx.update(_index_of(ds["recs"]))
    return idx


def named_stretches(ticker, ds=None):
    """THE SECURITIES A TICKER NAMED, IN TIME ORDER (named_on for every date at once, 2026-10-11): [(from, to, id)] - each stretch a
    security carried `ticker`; the holder's last runs on past the dataset's last session (to None), as named_on reads it."""
    ds = ds or _load()
    out = sorted(_label_index(ds).get(ticker, ()))
    h = holder_of(ticker, ds)
    if h is not None:
        j = max((i for i, x in enumerate(out) if x[2] == h), default=None)
        if j is None:
            raise ValueError("%s holds %s but carried it on no day" % (h, ticker))
        out[j] = (out[j][0], None, h)
    return out


def carrier_of(ticker, ds=None):
    """The permanent id of the security that carried `ticker` LAST, by any stretch of its history (BBBY is Beyond's - it carried BBBY until
    it became NXH); None when no security ever carried it."""
    ds = ds or _load()
    car = _cache(ds, "carriers")
    if not car:
        last = {}
        for m in ds["recs"]:
            for lab, a, b in m.get("labels") or []:
                if lab not in last or b > last[lab][0]:
                    last[lab] = (b, m["t"])
        car.update({lab: t for lab, (b, t) in last.items()})
    return car.get(ticker)


def resolve(text):
    """THE TYPED NAME: inside, a security is its permanent id and a ticker is exact - Polygon's are case-sensitive
    (a lowercase letter marks a kind: CpN is Citigroup's preferred N, CPN was Calpine; r a right, w when-issued) - so text a person
    types becomes a security HERE and nowhere else: a permanent id as itself; else the security holding the ticker typed exactly, else
    its upper case ("aapl" is Apple, "cpn" Calpine, "CpN" Citigroup's); else the one that carried it last (BBBY is Beyond's - a fund holds FB now, so FB is not Meta); None when none
    did. A dot is Polygon's form of the dataset's dash (BRK.B is BRK-B)."""
    ds = _load()
    t = str(text).strip().replace(".", "-")
    if not t:
        return None
    got = own_id(t, ds)
    if got is not None:
        return got
    for find in (holder_of, carrier_of):
        for c in (t, t.upper()):
            got = find(c, ds)
            if got is not None:
                return got
    return None


def members_named(tickers):
    """Metadata records for specific securities by their permanent ids (benchmarks, watchlist names, any-name search) - the
    dataset's identity facts about each, no universe. An id the dataset lacks is simply absent."""
    ds = _load()
    want = set(tickers)
    return json.dumps({"members": [_meta_moments(ds, m) for m in ds["recs"] if m["t"] in want]}).encode("utf-8")


def _close_slot(ticker, date):
    """(the name's last close on or before `date`, the slot of the world matrix it closes) or (None, None)."""
    ds = _load()
    m = ds["by_t"].get(ticker)
    if m is None:
        return None, None
    i = min(bisect.bisect_right(ds["dates"], date) - 1, m["last"])
    if i < m["first"]:
        return None, None
    px = series(ds, m, "px")[:i - m["first"] + 1]
    have = np.flatnonzero(~np.isnan(px))
    if not len(have):
        return None, None
    return float(px[have[-1]]), m["first"] + int(have[-1])


def close_asof(ticker, date):
    """A name's last close on or before `date` (real $, the security's splits applied) - the mark a broker gives a position on a day it
    did not trade; None when the name has no close by then (unknown, never a stand-in). The raw record, no universe mask."""
    return _close_slot(ticker, date)[0]


def close_asof_start(ticker, date):
    """THE MOMENT OF THAT CLOSE (2026-10-31, A MARK SAYS ITS MOMENT): the start (epoch ns) of the candle whose close close_asof gives - the
    world matrix's slot, labelled by whoever shows it; None when it gives none."""
    _px, k = _close_slot(ticker, date)
    return None if k is None else int(_load()["matrix"]["starts"][k])


def last_close(ticker):
    """The dataset's last close for a name (real $), None if unknown - close_asof at the dataset's end."""
    return close_asof(ticker, _load()["dates"][-1])


def _rig_one_load(fails):
    """ONE LOAD OF THE WORLD AT A TIME (2026-11-07): the load itself stood in for (_loaded: counted, 0.6 s), the real _load_full around it -
    three callers at once: the first loads, a second whose ask is cancelled while it waits stops at its cancel, a third waits and reads what
    the first loaded."""
    import threading
    import derivations as _dv
    global _ds, _loaded
    was = (_world.version, _loaded, _ds)
    loads, out = [], {}

    def load_slowly(mt):
        global _ds
        loads.append(mt)
        time.sleep(0.6)
        _ds = {"mtime": mt, "loaded by": threading.current_thread().name}
        return _ds

    def ask(name, job=None):
        _dv.bind(job)
        t0 = time.perf_counter()
        try:
            out[name] = ("read", _load_full(), time.perf_counter())
        except _dv.JobCancelled:
            out[name] = ("stopped by its cancel", None, time.perf_counter())
        finally:
            _dv.bind(None)
    try:
        _world.version, _loaded, _ds = (lambda size, set_name=None: "the rig's version"), load_slowly, {"mtime": None}
        ths = [threading.Thread(target=ask, args=("first",), name="first"), threading.Thread(target=ask, args=("cancelled", "rig-load"), name="cancelled"),
               threading.Thread(target=ask, args=("third",), name="third")]
        ths[0].start()
        time.sleep(0.05)
        ths[1].start(); ths[2].start()
        time.sleep(0.1)
        cancelled_at = time.perf_counter()
        _dv.cancel_job("rig-load")
        for t in ths:
            t.join()
        ok = (len(loads) == 1 and out["first"][0] == "read" and out["third"][0] == "read" and out["third"][1] is out["first"][1]
              and out["cancelled"][0] == "stopped by its cancel" and out["cancelled"][2] - cancelled_at <= 0.2)
        if not ok:
            fails.append("ONE LOAD OF THE WORLD AT A TIME: one load for three callers, the third reading the first's world, the cancelled waiter stopped "
                         "within 0.2 s of its cancel: %s loads, %s" % (len(loads), {k: (v[0], round(v[2] - cancelled_at, 3)) for k, v in out.items()}))
    finally:
        _world.version, _loaded, _ds = was
        _dv._progdone("rig-load")


def _selftest():
    """THE ONE READ, rigged in memory over a matrix of two names and a week (no file): the cells the one accessor gives (every known
    split applied), the world as of a moment putting them back in that moment's units (a factor of 1.35 trillion - MULN's seven reverse
    splits - held); no value = NaN / None; value() is series() for one slot; member_closes masks by the universe; the wire carries series'
    values; the as-of world's calendar, labels and releases cut at the moment. Answers known by construction."""
    fails = []
    _rig_one_load(fails)
    F = ["px", "o", "h", "l", "vol", "vw"]
    cal = XT.Calendar.xnys()
    week = ["2024-03-04", "2024-03-05", "2024-03-06", "2024-03-07", "2024-03-08"]
    spans = XT.stretches(cal, [(d, d) for d in week])
    starts = np.array([x for x, _e in spans], dtype=np.int64); ends = np.array([e for _x, e in spans], dtype=np.int64)
    # THE MATRIX'S CELLS are the one accessor's numbers, every known split applied: A traded at 0.31, 0.45, -, 5.58, 6.00 with a x100
    # split from the second day and a x1.35e10 from the fourth (MULN's seven reverse splits), so its cells read 0.31 x 1.35e12, 0.45 x 1.35e10,
    # NaN, 5.58, 6.0; its shares as traded 2.0 M, 1.0 M, -, 3, 1.5 become shares / factor
    cube = np.full((2, 5, len(_world.FIELDS)), np.nan)
    C_, V_ = _world.FIELDS.index("c"), _world.FIELDS.index("v")
    cube[0, :, C_] = [0.31 * 1.35e12, 0.45 * 1.35e10, np.nan, 5.58, 6.0]
    cube[0, :, V_] = [2e6 / 1.35e12, 1e6 / 1.35e10, np.nan, 3.0, 1.5]
    cube[1, :, C_] = [10.0, 11.0, 12.0, 13.0, 14.0]; cube[1, :, V_] = [1e6] * 5
    for f_ in ("o", "h", "l", "vw"):
        cube[:, :, _world.FIELDS.index(f_)] = cube[:, :, C_]
    mx = {"cube": cube, "starts": starts, "ends": ends, "row": {"A": 0, "B": 1}, "ids": ["A", "B"], "first": np.array([0, 0]), "last": np.array([4, 4]), "cut": False}
    recs = [{"t": "A", "row": 0, "first": 0, "last": 4, "split_moments": [[int(starts[1]), 100.0], [int(starts[3]), 1.35e10]], "stretches": [["A", int(starts[0]), int(ends[4])]], "sp": [], "earn": []},
            {"t": "B", "row": 1, "first": 0, "last": 4, "split_moments": [], "stretches": [["B", int(starts[0]), int(ends[4])]], "sp": [], "earn": []}]
    ds = {"dates": week, "ends": ends, "matrix": mx, "fields": F, "recs": recs, "by_t": {m["t"]: m for m in recs}}
    a = series(ds, recs[0], "px")
    want = [0.31 * 1.35e12, 0.45 * 1.35e10, None, 5.58, 6.0]
    if not (np.isnan(a[2]) and all(abs(x - w) <= 1e-12 * abs(w) for x, w in zip(a[[0, 1, 3, 4]], [want[0], want[1], 5.58, 6.0]))):
        fails.append(f"prices x factor before each split, nothing from it, a trillion-scale price held, a missing day NaN: {a}")
    v = series(ds, recs[0], "vol")
    if not (abs(v[0] - 2.0 / 1.35e12) <= 1e-12 * v[0] and abs(v[3] - 3e-6) < 1e-18 and np.isnan(v[2])):
        fails.append(f"volume / factor: {v}")
    if [value(ds, recs[0], "px", i) for i in range(5)] != [None if np.isnan(x) else float(x) for x in a] or value(ds, recs[0], "px", 7) is not None:
        fails.append("value() is not series() for one day / outside the window is not None")
    if not np.array_equal(series(ds, recs[1], "px"), np.array([10.0, 11.0, 12.0, 13.0, 14.0])):
        fails.append("a record with no splits reads its cells / scale")
    global umask
    real_umask = umask
    try:
        umask = lambda ds_, m, kind, floor: np.array([True, True, True, False, True]) if m["t"] == "B" else np.ones(5, dtype=bool)
        mc = member_closes(ds, ["B", "A", "zz"], "sp500", 0)
        if list(mc) != ["A", "B"] or not np.isnan(mc["B"][3]) or mc["B"][4] != 14.0 or mc["A"][4] != 6.0:
            fails.append(f"member_closes: record order, the universe mask per day: {mc}")
        if member_closes(ds, ["b", "a"], "sp500", 0):
            fails.append("member_closes: a ticker is exact - b is not B")
    finally:
        umask = real_umask
    # THE WORLD AS OF A CLOSE (2026-10-08): A cut at d2 - its calendar d0..d2, A's cells end at d2, the split of d3 not yet known (only
    # the d1 split's x100 before d1), its label and earnings as of then; C, listed at d3, does not exist; every load inside the block is
    # that world, outside it the whole dataset; each world keeps its own caches
    recs[0].update(stretches=[["OLDA", int(starts[0]), int(ends[2])], ["A", int(starts[3]), int(ends[4])]], label="A", earn=[int(starts[1]) + 1, int(starts[3]) + 1])
    cC = {"t": "C", "row": 1, "first": 3, "last": 4, "split_moments": [], "stretches": [["C", int(starts[3]), int(ends[4])]], "sp": [], "earn": []}
    for m_ in recs + [cC]:
        m_.update(_names(m_["stretches"], m_["split_moments"]))              # a record carries its labels and splits as dates, made once (the world's own shape)
    full = dict(ds, mtime=1.0, recs=recs + [cC], by_t={m_["t"]: m_ for m_ in recs + [cC]})
    same = True
    for t_ in (int(ends[0]), int(ends[1]), int(ends[2]), int(ends[2]) - 1, int(starts[3]), int(starts[3]) + 1, int(ends[3]), int(ends[4]), int(ends[4]) + 10 ** 12):
        H_ = int(np.searchsorted(_slot_closes(full), t_, side="right")) - 1
        if H_ < 0:
            continue
        v_, c_ = _view(full, t_), _cut_as_before(full, t_)
        same = same and [dict(r) for r in v_["recs"]] == c_["recs"] and list(v_["by_t"]) == list(c_["by_t"]) and v_["dates"] == c_["dates"] and np.array_equal(v_["ends"], c_["ends"]) \
            and v_["as_of"] == c_["as_of"] and v_["mtime"] == c_["mtime"] and np.array_equal(_world.members_of(v_, "full", 0), _world.members_of(c_, "full", 0)[:, :v_["_H"] + 1]) and not _world.members_of(c_, "full", 0)[:, v_["_H"] + 1:].any() \
            and [r["issuer_primary"] for r in v_["recs"]] == [r["issuer_primary"] for r in c_["recs"]]
    if not same:
        fails.append("THE WORLD AS OF A MOMENT IS A VIEW (2026-10-29): the view differs from the cut as a copy at some moment - records, names, calendar, membership or issuer choice")
    # A KEPT ID IS TODAY'S NAME FOR A SECURITY, AS OF ANY MOMENT: A carried A from d3 (OLDA before), so A@d3 names A's record - its record's id at the
    # door (own_id, of today's world); the world as of d2 answers that id by A's record as of d2 (its label OLDA, its cells through d2), the view and the
    # copy alike; C@d3 names C, listed at d3, no record of the world as of d2; neither lists an id other than its records' own
    asked_as_of = []
    for w_ in (_view(full, int(ends[2])), _cut_as_before(full, int(ends[2]))):
        a_, c_ = own_id("A@" + week[3], full), own_id("C@" + week[3], full)
        m_ = w_["by_t"].get(a_)
        asked_as_of.append((a_, c_, None if m_ is None else (m_["label"], m_["last"]), c_ in w_["by_t"], "A@" + week[3] in w_["by_t"]))
    if asked_as_of != [("A", "C", ("OLDA", 2), False, False)] * 2:
        fails.append("A KEPT ID IS TODAY'S NAME FOR A SECURITY, AS OF ANY MOMENT: its record's id at the door, answered by that record as of the moment, the view and the copy alike; a security listed later is none; no world lists an id but its records' own: %s" % (asked_as_of,))
    # THE SET'S MEMBERSHIP IS ONE FACT (2026-11-09): /members answers the kept membership (world.members_of) - the names at no moment its rows, as of a moment its
    # column - and the rule is never worked out again for the answer (the world set's walk of every record was 9-12 s of the worker at a landing's first ask)
    made = _world.members_of(full, "full", 0)
    ruled = []
    real_umask = umask
    try:
        umask = lambda ds_, m, kind, floor: (ruled.append(m["t"]), real_umask(ds_, m, kind, floor))[1]
        whole = json.loads(members("full", 0, ds=full))
        as_of = {k_: json.loads(members("full", 0, int(starts[k_]) + 1, ds=full))["names"] for k_ in range(5)}
        at_end = {k_: json.loads(members("full", 0, int(ends[k_]), ds=full))["names"] for k_ in range(5)}
    finally:
        umask = real_umask
    if not ([m_["t"] for m_ in whole["members"]] == [full["recs"][r]["t"] for r in np.flatnonzero(made.any(axis=1))] == ["A", "B", "C"]
            and as_of == {k_: [full["recs"][r]["t"] for r in np.flatnonzero(made[:, k_])] for k_ in range(5)} and as_of[1] == ["A", "B"] and as_of[3] == ["A", "B", "C"] and not ruled):
        fails.append("THE SET'S MEMBERSHIP IS ONE FACT: /members answers the kept membership's rows and columns, the rule not worked out again: %s %s ruled %s" % ([m_["t"] for m_ in whole["members"]], as_of, ruled))
    # A DAY'S END NAMES THAT DAY: d2 ends at the moment d3 starts, and C is listed at d3 - as of d2's end the set is d2's (A, B), never the next day's
    if not (int(ends[2]) == int(starts[3]) and at_end == as_of and at_end[2] == ["A", "B"] and at_end[3] == ["A", "B", "C"]):
        fails.append("A DAY'S END NAMES THAT DAY: /members as of the end of a day answers that day's set, the next day's never: at the ends %s, inside the days %s" % (at_end, as_of))
    w2 = _view(full, int(ends[2]))
    a2 = series(w2, w2["by_t"]["A"], "px")
    ok_cut = (w2["dates"] == week[:3] and "C" not in w2["by_t"] and len(a2) == 3 and abs(a2[0] - 0.31 * 100) < 1e-9
              and abs(a2[1] - 0.45) < 1e-12 and np.isnan(a2[2]) and value(w2, w2["by_t"]["A"], "px", 3) is None
              and w2["by_t"]["A"]["label"] == "OLDA" and w2["by_t"]["A"]["earn"] == [int(starts[1]) + 1] and w2["mtime"] != full["mtime"]
              and np.array_equal(series(w2, w2["by_t"]["B"], "px"), np.array([10.0, 11.0, 12.0])))
    if not ok_cut:
        fails.append(f"the world as of d2: calendar, cells, splits known by then, a later listing absent, labels and earnings cut: {a2} {w2['by_t']['A'].get('label')}")
    global _load_full
    real_full = _load_full
    try:
        _load_full = lambda: full
        w = world_at(XT.stretches(XT.Calendar.xnys(), [(week[2], week[2])])[0][1])   # the world as known at the end of that trading day (the rig speaks days; the function takes the moment)
        inside = w
        ok_ctx = inside["dates"][-1] == week[2] and w["by_t"]["A"]["last"] == 2 and world_at(XT.stretches(XT.Calendar.xnys(), [(week[2], week[2])])[0][1]) is w   # the same moment, the same world (cached)
        ok_ctx = ok_ctx and _load() is full                                    # the world as it stands is untouched: nothing ambient
        cl2 = int(XT.closes_at(XT.Calendar.xnys(), [XT.stretches(XT.Calendar.xnys(), [(week[2], week[2])])[0][0]])[0])   # the session's close
        ok_ctx = ok_ctx and world_at(cl2)["dates"][-1] == week[2] and world_at(cl2 - 1)["dates"][-1] == week[1]   # A SESSION IS KNOWN AT ITS CLOSE (2026-10-26): as of the close the day is in; a moment before it, the day before is the last known
        _cache(inside, "masks")["x"] = 1
        ok_ctx = ok_ctx and "x" not in _cache(full, "masks")
        was = XT._PINNED                                                       # THE INSTANCE'S MOMENT BOUNDS EVERY READ: an instance's world as it stands, loaded through its now as the reader loads it (world.load_world)
        try:
            _world._PENDING["dq-rig"] = _world._pending_of({"securities": full["recs"]})   # THE UNITS OF A CELL AT NOW: the loader's units of the cube's rows (world.Units), the splits the rig's records know
            by_row = [m_["t"] for m_ in sorted(full["recs"], key=lambda m_: m_["row"])]
            _load_full = lambda: dict({k_: v_ for k_, v_ in full.items() if not k_.startswith("_")}, mtime=("held through", XT.now_ns()), matrix=dict(_world.held_through(full["matrix"], XT.now_ns()), units=_world.Units(by_row, "dq-rig")))   # a load of its own (its version, no cache of another's): the world a process loads is held through its now
            XT._PINNED = str(cl2 // 1_000_000)                                 # pinned at week[2]'s close: its day candle ends at midnight, after the moment - the world holds week[1] and the facts known by the close
            fz = _load()
            ok_frozen = fz["as_of"] == cl2 and fz["dates"][-1] == week[1] and len(fz["matrix"]["ends"]) == 2 and fz["by_t"]["A"]["last"] == 1 and fz["by_t"]["A"]["earn"] == [int(starts[1]) + 1]
            XT._PINNED = str(int(ends[2]) // 1_000_000)                        # pinned at week[2]'s end: its candle held, the two after it not, the split of d3 divided out
            fz = _load()
            ok_frozen = ok_frozen and fz["as_of"] == int(ends[2]) and fz["dates"][-1] == week[2] and abs(series(fz, fz["by_t"]["A"], "px")[1] - 0.45) < 1e-12   # the cells leave the cube in the units of now, divided by nothing more
            w1_ = world_at(int(ends[1]))
            ok_frozen = ok_frozen and abs(series(w1_, w1_["by_t"]["A"], "px")[1] - 0.45) < 1e-12 and abs(value(fz, fz["by_t"]["A"], "px", 1) - 0.45) < 1e-12   # a world before now: the splits between it and now alone divided out
            ok_frozen = ok_frozen and world_at(int(ends[4])) is world_at(int(ends[2])) is _load()   # a moment asked past the instance's now is its now: the world as it stands
            XT._PINNED = str(int(ends[4]) // 1_000_000 + 1)                     # pinned past the world's last candle: the whole world, nothing cut
            fz = _load()
            ok_frozen = ok_frozen and "as_of" not in fz and fz["matrix"]["cut"] is False and len(fz["matrix"]["ends"]) == 5
        finally:
            XT._PINNED = was
    finally:
        _load_full = real_full
        _WORLDS.clear()
    if not ok_ctx:
        fails.append("inside as_of every load is that world, outside it the whole dataset; each world keeps its own caches")
    if not ok_frozen:
        fails.append("THE INSTANCE'S MOMENT BOUNDS EVERY READ: pinned inside the world the world as it stands is the world as of the moment, its candles those ended by it (a day's at its close not yet); a moment asked past it is it; pinned past the last candle, the whole world")
    # THE TYPED NAME (2026-10-08): an id as itself; the holder of the ticker typed exactly, else its upper case; else its last
    # carrier; else none - a ticker is exact (CpN is not CPN)
    real_load = globals()["_load"]
    try:
        trecs = [{"t": "CpN@2018-01-02", "label": "CpN", "holder": True, "labels": [["CpN", "2018-01-02", "2026-10-07"]]},
                 {"t": "CPN@2018-01-02", "label": "CPN", "holder": True, "labels": [["CPN", "2018-01-02", "2018-03-08"]]},
                 {"t": "AAPL@2018-01-02", "label": "AAPL", "holder": True, "labels": [["AAPL", "2018-01-02", "2026-10-07"]]},
                 {"t": "BRK-B@2018-01-02", "label": "BRK-B", "holder": True, "labels": [["BRK-B", "2018-01-02", "2026-10-07"]]},
                 {"t": "FB@2018-01-02", "label": "META", "holder": True, "labels": [["FB", "2018-01-02", "2022-06-08"], ["META", "2022-06-09", "2026-10-07"]]},
                 {"t": "BBBY@2018-01-02", "label": "BBBY", "holder": False, "labels": [["BBBY", "2018-01-02", "2023-05-02"]]},
                 {"t": "OSTK@2018-01-02", "label": "NXH", "holder": True, "labels": [["OSTK", "2018-01-02", "2023-11-03"], ["BBBY", "2025-08-29", "2026-08-14"], ["NXH", "2026-08-17", "2026-10-07"]]}]
        tw = {"recs": trecs, "by_t": {m["t"]: m for m in trecs}}
        globals()["_load"] = lambda: tw
        got = [resolve(x) for x in ("CpN", "cpn", "CPN", "aapl", "brk.b", " AAPL ", "AAPL@2018-01-02", "FB", "meta", "BBBY", "ZZZZ", "")]
        want = ["CpN@2018-01-02", "CPN@2018-01-02", "CPN@2018-01-02", "AAPL@2018-01-02", "BRK-B@2018-01-02", "AAPL@2018-01-02", "AAPL@2018-01-02",
                "FB@2018-01-02", "FB@2018-01-02", "OSTK@2018-01-02", None, None]
        if got != want:
            fails.append(f"resolve: an id as itself; the holder exactly, else the upper case; else the last carrier; else none: {got}")
        if (holder_of("BBBY", tw), holder_of("NXH", tw), carrier_of("BBBY", tw), holder_of("FB", tw)) != (None, "OSTK@2018-01-02", "OSTK@2018-01-02", None):
            fails.append("holder_of: the security holding the ticker today, none when nobody does; carrier_of: the last to carry it")
        tw["dates"] = ["2018-01-02", "2026-10-07"]
        if (named_on("BBBY", "2020-06-01", tw), named_on("BBBY", "2025-12-01", tw), named_on("BBBY", "2024-01-02", tw), named_on("FB", "2021-01-04", tw),
                named_on("NXH", "2026-10-09", tw), named_on("FB", "2026-10-09", tw)) != ("BBBY@2018-01-02", "OSTK@2018-01-02", None, "FB@2018-01-02", "OSTK@2018-01-02", None):
            fails.append("named_on: the security whose history shows the ticker on the date (Bed Bath's BBBY in 2020, Beyond's in 2025, nobody's in 2024); after the data, the holder")
        asked_ = ("BBBY@2018-01-02", "OSTK@2018-01-02", "BBBY@2025-12-01", "BBBY@2024-01-02", "ZZZ@2020-01-01", "NXH@2026-10-09", "BBBY")
        got_ = tuple(own_id(x, tw) for x in asked_)
        if got_ != ("BBBY@2018-01-02", "OSTK@2018-01-02", "OSTK@2018-01-02", None, None, None, None) or resolve("BBBY@2025-12-01") != "OSTK@2018-01-02" \
                or sorted(tw["by_t"]) != sorted(m["t"] for m in trecs):
            fails.append("A KEPT NAME BECOMES ITS RECORD'S ID AT ONE PLACE (own_id): a record's id is itself; another id is the record whose labels show its ticker on its day (a piece of Beyond's, by its own words), typed it is that record's id; nobody that day, an unknown ticker, a day past the data, no day at all: none; the world lists its records under their own ids alone: %s" % (got_,))
        loads_ = []
        globals()["_load"] = lambda: (loads_.append(1), tw)[1]
        line_ = "close~sBBBY@2025-12-01/1D~/~close~sAAPL@2018-01-02/1D"
        plain_ = (owned_line("BBBY@2025-12-01 dip"), owned_line("sma:50(close)"), own_name("BBBY@2025-12-01 dip"), own_name("BBBY"), len(loads_))
        got_t = (owned_line(line_), owned_line("close~sZZZ@2020-01-01/1D"), plain_, own_name("BBBY@2025-12-01"), own_id("BBBY@2025-12-01 dip", tw))
        globals()["_load"] = lambda: tw
        if got_t != ("close~sOSTK@2018-01-02/1D~/~close~sAAPL@2018-01-02/1D", "close~sZZZ@2020-01-01/1D", ("BBBY@2025-12-01 dip", "sma:50(close)", "BBBY@2025-12-01 dip", "BBBY", 0),
                     "OSTK@2018-01-02", None):
            fails.append("A LINE'S SUBJECTS AND A VALUE AT A SECURITY'S PLACE UNDER THEIR RECORD'S ID (owned_line, own_name): a line's ~s subject respelt, an id nobody carried as written, nothing else in a text read (a name holding an id's form is no line), a line naming no subject asks no world; a whole id at a security's place is its record's, any other value - a name holding an id's form, a ticker - as written: %s" % (got_t,))
        tw["matrix"] = {"starts": [], "ends": []}
        named_ = [[x_["t"] for x_ in json.loads(members_named(ask_))["members"]] for ask_ in (["OSTK@2018-01-02"], ["BBBY@2025-12-01"])]
        if named_ != [["OSTK@2018-01-02"], []]:
            fails.append("members_named reads records by their own ids: a name kept outside the world is its record's at the door, never here: %s" % (named_,))
        gone, moved = NoSuchSecurity("ZZZ@2020-01-01"), NoSuchSecurity("BBBY@2025-12-01")
        if not (str(gone) == "ZZZ@2020-01-01 is not in the world" and str(moved) == "BBBY@2025-12-01 is now OSTK@2018-01-02" and isinstance(gone, LookupError)):
            fails.append("a security the world does not have under that id: said in words, with the id its security stands under where there is one: %s | %s" % (gone, moved))
        if (ticker_on("OSTK@2018-01-02", "2020-06-01", tw), ticker_on("OSTK@2018-01-02", "2026-01-05", tw), ticker_on("OSTK@2018-01-02", "2026-10-09", tw),
                ticker_on("BBBY@2018-01-02", "2026-10-09", tw), ticker_on("FB@2018-01-02", "2021-01-04", tw)) != ("OSTK", "BBBY", "NXH", None, "FB"):
            fails.append("ticker_on: the ticker the security carried on the date; after the data, the one it holds (none once another took it)")
    finally:
        globals()["_load"] = real_load
    _shown = tickers_of(["A@1", "gone@1"], {"by_t": {"A@1": {"label": "B"}}})
    if _shown != {"A@1": "B", "gone@1": None}:
        fails.append("tickers_of: a security is shown by its record's label, which need not be the ticker in its id; an id the world does not hold is None: %r" % (_shown,))
    print("dataset_query selftest:", "PASS" if not fails else "FAIL: " + " | ".join(fails))
    return not fails


if __name__ == "__main__":   # smoke test + rigged checks of the metadata / membership / last-close facts against the raw bins
    import sys
    import time
    if "--selftest" in sys.argv:
        sys.exit(0 if _selftest() else 1)
    fails = []
    for kind in ("sp500", "expanded", "full"):
        t0 = time.time()
        mem = json.loads(members(kind))
        print(f"{kind:9} members: {len(mem['members'])} records, {len(members(kind))/1e3:.0f} KB, {time.time()-t0:.2f}s")
        mx_ = _load()["matrix"]
        if mem["life"] != [int(mx_["starts"][0]) // 1_000_000, int(mx_["ends"][-1]) // 1_000_000]:
            fails.append(f"{kind}: /members' life differs from the kept data's")
        if any(a["first"] >= a["last"] for a in mem["members"] if a.get("first") is not None):
            fails.append(f"{kind}: a record's life (first, last as moments) is no stretch")
        for a in mem["members"]:                                     # two producers reading one field agree by construction, so the label itself is checked
            fam = macro_family(a)
            if fam and (a.get("sector"), a.get("sector_src")) != ("macro · " + fam, "macro"):
                fails.append(f"{kind}: {a['t']} serves sector {a.get('sector')!r} / {a.get('sector_src')!r}, not its macro family")
    ds = _load()
    N = len(ds["dates"])
    at_ = lambda i_: int(ds["matrix"]["ends"][i_])                      # the moment a kept trading day ends: the members as of it are that day's
    sp_ = set(json.loads(members("sp500", at=at_(N - 1)))["names"]); wm_ = set(json.loads(members("world", at=at_(N - 1)))["names"]); got_ = set(json.loads(members("sp500macro", at=at_(N - 1)))["names"])
    macro_ = {holder_of(t, ds) for t in MACRO_FAMILY if holder_of(t, ds) in wm_}   # the macro instruments alive on the last day (the world holds all of them by construction)
    print(f"sp500macro {len(got_)} names on the last day = {len(sp_)} index members + {len(macro_)} macro instruments")
    if got_ != sp_ | macro_ or len(macro_) < 20 or (sp_ & macro_):
        fails.append(f"sp500macro: the last day's members are not the index's plus the macro instruments ({len(got_)} vs {len(sp_ | macro_)})")
    for kind, i in (("sp500", N - 1), ("sp500", 0), ("expanded", N - 1), ("expanded", 1000)):   # per-day membership == the names whose masked px at i is present (the slice's own rule)
        got = set(json.loads(members(kind, at=at_(i)))["names"])
        if i < N - 1 and set(json.loads(members(kind, at=at_(i) + 1))["names"]) != set(m["t"] for m in ds["recs"] if m["first"] <= i + 1 <= m["last"] and umask(ds, m, kind, FLOOR)[i + 1 - m["first"]]):
            fails.append(f"{kind} day {i}: a moment just after the day's end names the next day's members")
        want = set()
        for m in ds["recs"]:
            if m["first"] <= i <= m["last"]:
                mk = umask(ds, m, kind, FLOOR)
                if mk[i - m["first"]] and value(ds, m, "px", i) is not None:
                    want.add(m["t"])
        # a member day whose px is NULL (a data gap inside membership) is a member by the mask but has no price — the /members contract is the MASK; count both readings
        mask_only = set(m["t"] for m in ds["recs"] if m["first"] <= i <= m["last"] and umask(ds, m, kind, FLOOR)[i - m["first"]])
        print(f"{kind:9} day {i}: {len(got)} members (mask) · {len(want)} with a price · gap-days {len(mask_only - want)}")
        if got != mask_only:
            fails.append(f"{kind} day {i}: /members names != umask")
    for t in (holder_of("AAPL", ds), holder_of("SPY", ds), holder_of("RSP", ds)):
        m = ds["by_t"][t]
        px = series(ds, m, "px")
        want = float(px[~np.isnan(px)][-1])
        if last_close(t) != want:
            fails.append(f"last_close {t}: {last_close(t)} != {want}")
    if last_close("NOPE_X") is not None:
        fails.append("last_close of an unknown name is not None")
    aapl = holder_of("AAPL", ds)
    mA = ds["by_t"][aapl]; pxA = series(ds, mA, "px"); kA = len(pxA) - 40
    dA = ds["dates"][mA["first"] + kA]
    if close_asof(aapl, dA) != float(pxA[kA]) or close_asof(aapl, "1900-01-01") is not None or close_asof("NOPE_X", dA) is not None:
        fails.append("close_asof: the close on a session, None before the name's first, None for an unknown name")
    sat = next(d for d in ("2026-09-26", "2025-09-27") if d not in ds["dates"])
    prior = ds["dates"][__import__("bisect").bisect_right(ds["dates"], sat) - 1]
    if close_asof(aapl, sat) != close_asof(aapl, prior):
        fails.append("close_asof on a day with no session is the close of the session before")
    nm = json.loads(members_named([holder_of("SPY", ds), aapl, "AAPL", "NOPE_X"]))["members"]
    if sorted(x["t"] for x in nm) != sorted([aapl, holder_of("SPY", ds)]):
        fails.append(f"members_named: {[x['t'] for x in nm]}")
    print("PASS" if not fails else "FAIL: " + " | ".join(fails))
    sys.exit(1 if fails else 0)
