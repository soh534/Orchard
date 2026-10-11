"""Serve consistent universe SLICES from the one dataset (paths.DATASET_BIN + manifest).

The dataset stores FACTS only — raw splice-repaired prices + the in_sp flag (external
index membership). Every universe is a FILTER computed here, at query time, and cached;
the cache is dropped whenever the dataset file changes (dirty). This is the single source
of truth; the browser is a pure consumer that asks for a universe and receives exactly
that slice — a name's prices are present only on the days it belongs to the requested
universe (whole-universe slice, never per-ticker).

THE DATASET AS IT STOOD AT A DATE'S CLOSE (2026-10-08: model the world, then make wrong impossible): inside
`with as_of(date):` every load of the dataset - so every read, every universe, every measure and clustering built on it - is the
world of that close: its calendar ends there, a security listed later does not exist, each record's cells end there (its window and
its stored runs cut, so a read past the close finds nothing), only the splits, ticker labels and earnings days known by then apply,
and the one-tile-per-issuer choice is made from what had traded by then. A fact derived inside the block cannot have seen what came
after - not checked, impossible. The facts the store holds without a date (shares, the GICS sector, the latest EPS) are today's: the
dataset has no history of them. Each world keeps its own caches.

Wire format of a slice: [uint32 manifest-length][manifest JSON][concatenated bins in the manifest's cell],
i.e. the dataset's own encoding, restricted + universe-masked. The cell (int64 since 2026-10-02: the day store's exact
cells) is read from the manifest, never assumed: a dataset without it was written by an older build and is refused.
"""

import bisect
import contextvars
import fileio
import json
import struct
import sys
import threading
import time
from collections import OrderedDict
from contextlib import contextmanager
from pathlib import Path

import numpy as np
import pandas as pd

import dataset_meta as _dm

HERE = Path(__file__).resolve().parent
from paths import DATASET_BIN as BIN, DATASET_MAN as MAN   # .local/derived — rebuilt from the store, never a source

LOOK = 63          # trailing sessions for the dollar-volume median
MIN_OBS = 30       # need this many observed sessions to judge liquidity

_ds = {"mtime": None}
_AS_OF = contextvars.ContextVar("orchard_dataset_as_of", default=None)   # the close a block of code sees the world as of (as_of)
_WORLDS = OrderedDict()                            # (dataset mtime, date) -> the world as of that close (a few kept)
_WORLDS_MAX = 6
_WORLDS_LOCK = threading.Lock()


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
MACRO_FAMILY = {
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
    """The dataset this code may see: the whole of it, or - inside `with as_of(date):` - the world as it stood at that close."""
    full = _load_full()
    d = _AS_OF.get()
    return full if d is None else _world_as_of(full, d)


@contextmanager
def as_of(date):
    """Everything inside the block sees the dataset as it stood at `date`'s close (the last session on or before it): yields that
    world. A thread the block starts does not carry it - the code that derives a fact as of a date runs in the block's thread."""
    tok = _AS_OF.set(date)
    try:
        yield _load()
    finally:
        _AS_OF.reset(tok)


def _world_as_of(full, date):
    key = (full["mtime"], date)
    with _WORLDS_LOCK:
        w = _WORLDS.get(key)
        if w is not None:
            _WORLDS.move_to_end(key)
            return w
    w = _cut(full, date)
    with _WORLDS_LOCK:
        _WORLDS[key] = w
        while len(_WORLDS) > _WORLDS_MAX:
            _WORLDS.popitem(last=False)
    return w


def _cut(full, date):
    """The world as of `date`'s close (see the module head) - pure."""
    dates = full["dates"]
    H = bisect.bisect_right(dates, date) - 1
    if H < 0:
        raise ValueError("no session on or before %s: the dataset holds nothing as of then" % date)
    dH = dates[H]
    recs = []
    for m in full["recs"]:
        if m["first"] > H:
            continue                                         # listed later: it does not exist yet
        last = min(m["last"], H)
        n = last - m["first"] + 1
        c = {k: v for k, v in m.items() if k not in ("off", "issuer_primary")}
        c["last"] = last
        c["off"] = {f: [o, min(ln, n)] for f, (o, ln) in m["off"].items()}   # each stored run (one cell a day) ends at the close
        c["splits"] = [sp for sp in (m.get("splits") or []) if sp[0] <= dH]
        later = 1.0                                          # the splits after the close: the undated per-share facts (today's) in that day's units
        for first, factor in (m.get("splits") or []):
            if first > dH:
                later *= factor
        if later != 1.0:
            for k in ("shares", "class_shares"):
                if c.get(k) is not None:
                    c[k] = c[k] * later
            if c.get("eps") is not None:
                c["eps"] = c["eps"] / later
        if m.get("labels"):
            labs = [list(l) for l in m["labels"] if l[1] <= dH]
            if labs:
                labs[-1][2] = min(labs[-1][2], dH)
                c["labels"], c["label"] = labs, labs[-1][0]
        c["earn"] = [e for e in (m.get("earn") or []) if e <= H]
        recs.append(c)
    world = {k: v for k, v in full.items() if not k.startswith("_")}   # no cache of the whole dataset carries over
    world.update(mtime=(full["mtime"], "as of", dH), dates=dates[:H + 1], recs=recs, by_t={m["t"]: m for m in recs}, as_of=dH)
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
    """Load (or reload on change) the dataset; a change starts every cache afresh (each world keeps its own). The builder commits
    manifest-then-blob atomically and stamps blob_len in the manifest; a read that lands between the
    two replacements (or on a foreign/partial pair) fails the length check and is retried briefly —
    never cached, so a torn moment can't become a permanently wrong dataset in memory."""
    global _ds
    mt = fileio.stat(BIN).st_mtime
    if _ds.get("mtime") == mt:
        return _ds
    for attempt in range(10):
        man = fileio.read_json(MAN)
        buf = fileio.read_bytes(BIN)
        mt = fileio.stat(BIN).st_mtime
        if man.get("blob_len") == len(buf):
            break
        time.sleep(0.2)                                          # the builder is mid-commit: manifest replaced, blob not yet
    else:
        raise RuntimeError(f"{BIN.name} ({len(buf)} B) does not match its manifest (blob_len={man.get('blob_len')}) — rebuild in progress or an incomplete build")
    for m in man["members"]:                                     # the display sector is DERIVED here, at load, from the two stored facts (gics, sic) — never stored in the view
        m["sector"], m["sector_src"] = _dm.display_sector(m.get("gics"), m.get("sic"), m.get("kind"), macro_family(m))
    fresh = dict(mtime=mt, buf=buf, recs=man["members"], dates=man["dates"], by_t={m["t"]: m for m in man["members"]},
                 cell=np.dtype(man["cell"]), scales=man["scales"], null=man["null"], fields=man["fields"], coverage=man.get("coverage") or {})
    liq = {}                                                     # TOTAL dollar volume over a listing's life — only for the multi-listing issuers (a few thousand records, once per dataset); total, not mean: a when-issued stub that traded heavily for a week (KVUEw) must not outrank the enduring listing
    for cik, ms in _dm.issuer_groups(man["members"]).items():
        for m in ms:
            px = series(fresh, m, "px"); vol = series(fresh, m, "vol")
            ok = ~np.isnan(px) & ~np.isnan(vol)
            liq[m["t"]] = float(np.sum(px[ok] * vol[ok])) if ok.any() else 0.0
    prim = _dm.issuer_primaries(man["members"], liq)             # ONE tile per issuer: which listing carries the company's market cap (the others are classes of it)
    for m in man["members"]:
        m["issuer_primary"] = prim.get(m["t"])
    _ds = fresh                                                  # ATOMIC swap (2026-08-30, found as an intermittent KeyError:'buf' 500 under the threaded child during a rebuild commit): the old `_ds.clear(); _ds.update(...)` left a WINDOW where a concurrent reader saw an empty dict. Rebinding the name is atomic — every reader holds either the complete old dataset or the complete new one, never a torn middle.
    return _ds


def _ints(ds, m, name):
    """A record's cells as the store holds them (as traded, scaled ints) - read only by series / value / the wire, never outside this module."""
    off, ln = m["off"][name]
    cell = ds["cell"]
    return np.frombuffer(ds["buf"][off:off + ln * cell.itemsize], dtype=cell)


def _bytes(ds, m, name):
    off, ln = m["off"][name]
    return np.frombuffer(ds["buf"][off:off + ln], dtype=np.uint8)


PRICE_FIELDS = ("px", "o", "h", "l", "vw")
FLOOR = 50e6                                       # THE UNIVERSE'S DOLLAR-VOLUME FLOOR (one constant, 2026-10-03): a name is a member on a day its trailing dollar volume clears it


def _split_factors(ds, m):
    """The security's split factor on each day of its window: the product of every split whose first session is after that day
    (prices x it, volume / it). Cached per record on the loaded dataset."""
    cache = ds.setdefault("_fac", {})
    f = cache.get(m["t"])
    if f is None:
        dates, a, b = ds["dates"], m["first"], m["last"] + 1
        f = np.ones(b - a)
        for first, factor in m["splits"]:
            f[:bisect.bisect_left(dates, first, a, b) - a] *= factor
        cache[m["t"]] = f
    return f


def series(ds, m, field):
    """THE ONE READ OF A RECORD'S DAILY FACTS (2026-10-02): its window [first..last] in real units (prices $, volume millions of
    shares), the security's splits applied - every bar dated before a split's first session has its prices x factor and its volume
    / factor, the rule candles.bars applies to its minutes - NaN where the store has no value. The cells hold the bars as
    traded (exact, never too large to store); a split-adjusted price of trillions of dollars a share (a serial reverse-splitter's
    early years) is computed here, in 64-bit floating point, never stored."""
    raw = _ints(ds, m, field)
    out = np.where(raw == ds["null"], np.nan, raw / ds["scales"][field])
    if m["splits"] and (field in PRICE_FIELDS or field == "vol"):
        f = _split_factors(ds, m)
        out = out * f if field in PRICE_FIELDS else out / f
    return out


def value(ds, m, field, i):
    """One record's field on global day i - series' arithmetic for that one day - or None outside its window / where the store has
    no value (the per-day read of the whole-market rows: no full-window expansion)."""
    if i < m["first"] or i > m["last"]:
        return None
    x = _ints(ds, m, field)[i - m["first"]]
    if x == ds["null"]:
        return None
    v = x / ds["scales"][field]
    if m["splits"] and (field in PRICE_FIELDS or field == "vol"):
        f = _split_factors(ds, m)[i - m["first"]]
        v = v * f if field in PRICE_FIELDS else v / f
    return float(v)


def member_closes(ds, tickers, set_kind, floor):
    """{ticker: the close per calendar day (NaN where unpriced or out of the universe)} for a group's members, in record order -
    the universe mask per day (point in time). THE one member read of every group computation (the group index, the composite
    returns, the basket)."""
    return _member_prices(ds, tickers, set_kind, floor, "px")


def member_opens(ds, tickers, set_kind, floor):
    """member_closes' opens: the price a basket is bought at (the open of the candle after the last one it was chosen from)."""
    return _member_prices(ds, tickers, set_kind, floor, "o")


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
    """Per-window uint8: 1 where the trailing-63-session MEDIAN dollar-volume >= floor.
    Computed from stored volume × price — never stored (a derivation, not a fact)."""
    px, vol = series(ds, m, "px"), series(ds, m, "vol")                 # $, millions of shares
    dv = px * vol * 1e6                                                 # dollars traded that day
    med = pd.Series(dv).rolling(LOOK, min_periods=MIN_OBS).median().to_numpy()
    return (med >= floor).astype(np.uint8)


def umask(ds, m, kind, floor):
    """Per-window boolean membership mask for one record in a universe — the ONE place universe
    membership is decided, shared by slice-serving AND the derivation layer so they can't drift."""
    w = m["last"] - m["first"] + 1
    if kind == "full":
        return np.ones(w, dtype=bool)
    if kind == "sp500":
        return _bytes(ds, m, "in_sp").astype(bool)
    if kind == "sp500macro":
        return np.ones(w, dtype=bool) if listed(m, MACRO_FAMILY) else _bytes(ds, m, "in_sp").astype(bool)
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
        # macro hierarchy. expanded's members (stocks on the floor + curated single-commodity ETVs)
        # PLUS the non-equity wrappers the type filter excluded (rates ladder, credit, currencies,
        # spot bitcoin — atoms by necessity: no finer US-listed decomposition exists), MINUS the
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


def _build_wire(ds, items):
    """Encode (record, per-window boolean mask) pairs into the compact wire the browser decodes:
    [uint32 manifest-length][manifest JSON][concatenated float64 bins: series' values, real units, the splits applied]. A day where
    mask is False reads NaN, as does a day with no value. The ONE encoder — shared by universe slices and named-series requests."""
    FIELDS = ds["fields"]
    blob = bytearray()
    members = []
    for m, mask in items:
        rec = {k: m.get(k) for k in META_KEYS}
        rec["off"] = {}
        for fld in FIELDS:
            a = np.where(mask, series(ds, m, fld), np.nan)
            rec["off"][fld] = [len(blob), len(a)]
            blob += a.tobytes()
        members.append(rec)
    man = {"dates": ds["dates"], "fields": FIELDS, "cell": "<f8", "members": members}
    mj = json.dumps(man).encode("utf-8")
    mj += b" " * ((-(4 + len(mj))) % 8)                                 # pad the manifest so the float64 bins start 8-aligned for the browser's Float64Array views (JSON ignores trailing spaces)
    return struct.pack("<I", len(mj)) + mj + bytes(blob)


def slice_universe(kind="sp500", floor=FLOOR, progress=None):
    """Return the compact wire blob for a universe. kind: sp500 | expanded | full.
    `progress(done, total)` (optional) is called through the membership loop so a cold slice — whose
    expanded umask cost (~4.4s) is paid BEFORE the first response byte — can report a real bar over
    that time-to-first-byte, instead of the download bytes-bar sitting frozen at 0. Kept as a callback
    so this module stays pure slicing; serve.py binds it to the /progress registry."""
    ds = _load()
    ckey = (kind, float(floor))
    _slice_cache = _cache(ds, "slices")
    if ckey in _slice_cache:
        return _slice_cache[ckey]
    items = []
    recs = ds["recs"]
    N = len(recs)
    for k, m in enumerate(recs):
        if progress is not None and (k & 255) == 0:
            progress(k, N)
        mask = umask(ds, m, kind, floor)
        if mask.any():                                                 # in this universe on at least one day
            items.append((m, mask))
    resp = _build_wire(ds, items)
    _slice_cache[ckey] = resp
    return resp


def slice_names(tickers):
    """Compact wire for specific tickers, UNMASKED (raw full-window series) — benchmarks (SPY, RSP)
    and on-demand names. Raw facts, served straight from the dataset; NOT part of any universe."""
    ds = _load()
    want = set(tickers)
    items = []
    for m in ds["recs"]:
        if m["t"] in want:
            w = m["last"] - m["first"] + 1
            items.append((m, np.ones(w, dtype=bool)))
    return _build_wire(ds, items)


def _meta(m):
    """One record's metadata (identity facts only — never a price array): the browser's INSTR shape. The sector is
    the one derived at load (dataset_meta.display_sector), the same label the slice and the server's derivations hold."""
    d = {k: m.get(k) for k in META_KEYS}
    d["earn"] = m.get("earn") or []
    return d


def members(kind="sp500", floor=FLOOR, i=None):
    """The universe's MEMBERSHIP as metadata JSON — the browser holds no price matrix, so this is what it
    boots on and asks per day. i=None: every record in the universe on at least one day (the same list a
    slice carries) + the calendar; i=<day index>: the tickers whose membership holds ON that day (the
    umask at i — the SAME membership every server derivation uses at that cursor). Cached per dataset."""
    ds = _load()
    key = ("members", kind, float(floor), None if i is None else int(i))
    _members_cache = _cache(ds, "members")
    hit = _members_cache.get(key)
    if hit is not None:
        return hit
    if i is None:
        out = {"set": kind, "dates": ds["dates"], "members": [_meta(m) for m in ds["recs"] if umask(ds, m, kind, floor).any()]}
    else:
        i = int(i)
        if i < 0 or i >= len(ds["dates"]):
            raise ValueError(f"day index {i} outside the calendar (0..{len(ds['dates']) - 1})")
        names = []
        for m in ds["recs"]:
            if m["first"] <= i <= m["last"] and umask(ds, m, kind, floor)[i - m["first"]]:
                names.append(m["t"])
        out = {"set": kind, "i": i, "names": names}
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


def ticker_now(m):
    """The ticker a security carries today - its label while it HOLDS it (identity: the record that carried it last); None once another
    security took it. THE EDGE FROM AN ID TO THE WORLD'S NAMES: what the facts keyed by ticker are read by - Polygon's live rows and the
    session under way, the reference store, IBKR's symbol."""
    return m["label"] if m.get("holder") else None


def ticker_on(sid, date, ds=None):
    """The ticker security `sid` carried on `date` (its labels); after the dataset's last session, the one it holds now (ticker_now);
    None when it carried none then. An unknown id is refused."""
    ds = ds or _load()
    m = ds["by_t"].get(sid)
    if m is None:
        raise LookupError("%s: no such security in the dataset" % sid)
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
        for m in ds["recs"]:
            for lab, a, b in m.get("labels") or []:
                idx.setdefault(lab, []).append((a, b, m["t"]))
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
    """THE TYPED NAME (2026-10-08): inside, a security is its permanent id and a ticker is exact - Polygon's are case-sensitive
    (a lowercase letter marks a kind: CpN is Citigroup's preferred N, CPN was Calpine; r a right, w when-issued) - so text a person
    types becomes a security HERE and nowhere else: a permanent id as itself; else the security holding the ticker typed exactly, else
    its upper case ("aapl" is Apple, "cpn" Calpine, "CpN" Citigroup's); else the one that carried it last (BBBY is Beyond's - a fund holds FB now, so FB is not Meta); None when none
    did. A dot is Polygon's form of the dataset's dash (BRK.B is BRK-B)."""
    ds = _load()
    t = str(text).strip().replace(".", "-")
    if not t:
        return None
    if t in ds["by_t"]:
        return t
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
    return json.dumps({"members": [_meta(m) for m in ds["recs"] if m["t"] in want]}).encode("utf-8")


def close_asof(ticker, date):
    """A name's last close on or before `date` (real $, the security's splits applied) - the mark a broker gives a position on a day it
    did not trade; None when the name has no close by then (unknown, never a stand-in). The raw record, no universe mask."""
    ds = _load()
    m = ds["by_t"].get(ticker)
    if m is None:
        return None
    i = min(bisect.bisect_right(ds["dates"], date) - 1, m["last"])
    if i < m["first"]:
        return None
    px = series(ds, m, "px")[:i - m["first"] + 1]
    px = px[~np.isnan(px)]
    return float(px[-1]) if len(px) else None


def last_close(ticker):
    """The dataset's last close for a name (real $), None if unknown - close_asof at the dataset's end."""
    return close_asof(ticker, _load()["dates"][-1])


def _selftest():
    """THE ONE READ, rigged in memory (no dataset file): cells as traded, the record's splits applied on the read - prices x factor
    and volume / factor before each split's first session, nothing from it on; a factor of 1.35 trillion (MULN's seven reverse splits)
    held; no value = NaN / None; value() is series() for one day; member_closes masks by the universe; the wire carries series'
    values. Answers known by construction."""
    fails = []
    F = ["px", "o", "h", "l", "vol", "vw"]
    sc = {"px": 1_000_000, "o": 1_000_000, "h": 1_000_000, "l": 1_000_000, "vol": 1_000_000_000_000, "vw": 1_000_000}
    NUL = -9223372036854775808
    dates = ["d0", "d1", "d2", "d3", "d4"]
    cells = {"A": {"px": [310_000, 450_000, NUL, 5_580_000, 6_000_000], "vol": [2_000_000_000_000, 1_000_000_000_000, NUL, 3_000_000, 1_500_000]},
             "B": {"px": [10_000_000, 11_000_000, 12_000_000, 13_000_000, 14_000_000], "vol": [1_000_000] * 5}}
    recs = [{"t": "A", "first": 0, "last": 4, "splits": [["d1", 100.0], ["d3", 1.35e10]]},     # 1.35e12 before d1, 1.35e10 on d1..d2
            {"t": "B", "first": 0, "last": 4, "splits": []}]
    buf = bytearray()
    for m in recs:
        m["off"] = {}
        for f in F:
            col = cells[m["t"]].get(f) or cells[m["t"]]["px"]
            m["off"][f] = [len(buf), len(col)]
            buf += np.array(col, dtype="<i8").tobytes()
    ds = {"dates": dates, "buf": bytes(buf), "cell": np.dtype("<i8"), "scales": sc, "null": NUL, "fields": F, "recs": recs, "by_t": {m["t"]: m for m in recs}}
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
        w = _build_wire(ds, [(recs[0], np.array([True, True, True, True, False]))])
        ml = struct.unpack("<I", w[:4])[0]
        man = json.loads(w[4:4 + ml])
        o, n = man["members"][0]["off"]["px"]
        got = np.frombuffer(w[4 + ml + o:4 + ml + o + 8 * n], dtype="<f8")
        if man["cell"] != "<f8" or (4 + ml) % 8 or not (np.allclose(got[[0, 1, 3]], a[[0, 1, 3]], rtol=0, atol=0) and np.isnan(got[2]) and np.isnan(got[4])):
            fails.append(f"the wire carries series' values, masked days NaN, 8-aligned: {man.get('cell')} {got}")
    finally:
        umask = real_umask
    # THE WORLD AS OF A CLOSE (2026-10-08): A cut at d2 - its calendar d0..d2, A's cells end at d2, the split of d3 not yet known (only
    # the d1 split's x100 before d1), its label and earnings as of then; C, listed at d3, does not exist; every load inside the block is
    # that world, outside it the whole dataset; each world keeps its own caches
    recs[0].update(labels=[["OLDA", "d0", "d2"], ["A", "d3", "d4"]], label="A", earn=[1.5, 3.5])
    cC = {"t": "C", "first": 3, "last": 4, "splits": [], "off": {f: list(recs[1]["off"][f]) for f in F}}
    full = dict(ds, mtime=1.0, recs=recs + [cC], by_t={m["t"]: m for m in recs + [cC]})
    w2 = _cut(full, "d2")
    a2 = series(w2, w2["by_t"]["A"], "px")
    ok_cut = (w2["dates"] == ["d0", "d1", "d2"] and "C" not in w2["by_t"] and len(a2) == 3 and abs(a2[0] - 0.31 * 100) < 1e-9
              and abs(a2[1] - 0.45) < 1e-12 and np.isnan(a2[2]) and value(w2, w2["by_t"]["A"], "px", 3) is None
              and w2["by_t"]["A"]["label"] == "OLDA" and w2["by_t"]["A"]["earn"] == [1.5] and w2["mtime"] != full["mtime"]
              and np.array_equal(series(w2, w2["by_t"]["B"], "px"), np.array([10.0, 11.0, 12.0])))
    if not ok_cut:
        fails.append(f"the world as of d2: calendar, cells, splits known by then, a later listing absent, labels and earnings cut: {a2} {w2['by_t']['A'].get('label')}")
    global _load_full
    real_full = _load_full
    try:
        _load_full = lambda: full
        with as_of("d2") as w:
            inside = _load()
            ok_ctx = inside is w and inside["dates"][-1] == "d2" and _load()["by_t"]["A"]["last"] == 2
        ok_ctx = ok_ctx and _load() is full
        _cache(inside, "masks")["x"] = 1
        ok_ctx = ok_ctx and "x" not in _cache(full, "masks")
    finally:
        _load_full = real_full
        _WORLDS.clear()
    if not ok_ctx:
        fails.append("inside as_of every load is that world, outside it the whole dataset; each world keeps its own caches")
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
        if (ticker_on("OSTK@2018-01-02", "2020-06-01", tw), ticker_on("OSTK@2018-01-02", "2026-01-05", tw), ticker_on("OSTK@2018-01-02", "2026-10-09", tw),
                ticker_on("BBBY@2018-01-02", "2026-10-09", tw), ticker_on("FB@2018-01-02", "2021-01-04", tw)) != ("OSTK", "BBBY", "NXH", None, "FB"):
            fails.append("ticker_on: the ticker the security carried on the date; after the data, the one it holds (none once another took it)")
    finally:
        globals()["_load"] = real_load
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
        b = slice_universe(kind)
        n = json.loads(b[4:4 + struct.unpack("<I", b[:4])[0]])
        print(f"{kind:9} {len(n['members'])} names, {len(b)/1e6:.1f} MB, {time.time()-t0:.2f}s")
        t0 = time.time()
        mem = json.loads(members(kind))
        print(f"{kind:9} members: {len(mem['members'])} records, {len(members(kind))/1e3:.0f} KB, {time.time()-t0:.2f}s")
        if [m["t"] for m in mem["members"]] != [m["t"] for m in n["members"]] or mem["dates"] != n["dates"]:
            fails.append(f"{kind}: /members records or calendar differ from the slice")
        for k in [k for k in META_KEYS if k != "earn"]:
            if any(a.get(k) != b_.get(k) for a, b_ in zip(mem["members"], n["members"])):
                fails.append(f"{kind}: metadata field {k} differs from the slice")
        for a in n["members"]:                                       # two producers reading one field agree by construction, so the label itself is checked
            fam = macro_family(a)
            if fam and (a["sector"], a["sector_src"]) != ("macro · " + fam, "macro"):
                fails.append(f"{kind}: {a['t']} serves sector {a['sector']!r} / {a['sector_src']!r}, not its macro family")
    ds = _load()
    N = len(ds["dates"])
    sp_ = set(json.loads(members("sp500", i=N - 1))["names"]); wm_ = set(json.loads(members("world", i=N - 1))["names"]); got_ = set(json.loads(members("sp500macro", i=N - 1))["names"])
    macro_ = {holder_of(t, ds) for t in MACRO_FAMILY if holder_of(t, ds) in wm_}   # the macro instruments alive on the last day (the world holds all of them by construction)
    print(f"sp500macro {len(got_)} names on the last day = {len(sp_)} index members + {len(macro_)} macro instruments")
    if got_ != sp_ | macro_ or len(macro_) < 20 or (sp_ & macro_):
        fails.append(f"sp500macro: the last day's members are not the index's plus the macro instruments ({len(got_)} vs {len(sp_ | macro_)})")
    for kind, i in (("sp500", N - 1), ("sp500", 0), ("expanded", N - 1), ("expanded", 1000)):   # per-day membership == the names whose masked px at i is present (the slice's own rule)
        got = set(json.loads(members(kind, i=i))["names"])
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
