"""THE ONE READER for research scripts: .local/derived/dataset.bin (the dataset the server slices) in the D shape the
studies were written against — the retired data.js dump's `window.MARKET_DATA` object:

    D = {"dates": [...], "stocks": [rec], "extras": [rec], "spy": [close], "spyO": [open], "watch": [...],
         "drawdowns": [{s, t, dep}]}
    rec = {t, name, sector, gics, sic, shares, eps, earn, first, last, px, o, h, l, vol, vw, mfm}
      stocks = the survivorship-free S&P universe, PIT-masked (a member's arrays are None outside its
               membership days — dataset_query.umask("sp500")), full-calendar Python lists, values =
               stored int / scale (px/o/h/l/vw in $, vol in MILLIONS of shares), mfm from h/l/c;
      extras = the watchlist names outside the S&P, RAW (unmasked) full history.

Decoding is viz/strategy.universe / raw_rec — the very records the server's engine runs on — so a study
reads exactly what the app computes with. `fingerprint()` identifies the snapshot read (a study is only
reproducible against the dataset it saw).
"""

import datetime as dt
import hashlib
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

import strategy as engine                       # noqa: E402  (library/strategy.py: universe(), raw_rec()) -- a sibling now
import dataset_query as dq                      # noqa: E402
import fileio                                   # noqa: E402
import derivations                              # noqa: E402  (spy drawdown bands)
import dataset_meta as dm                       # noqa: E402  (the watchlist)
import env  # noqa: E402,F401                        # where this process stands: where its starter named it, else a session's own (env.stand_as)


def load(kind="sp500", floor=dq.FLOOR):
    """The D object (see the module docstring). kind/floor pick the universe `stocks` holds."""
    u = engine.universe(kind, floor)
    stocks = u["stocks"]
    have = {r["t"] for r in stocks}
    watch = dq.watched()                                         # each watched security under its record's id, once (dataset_query.watched)
    extras = []
    for t in watch:
        if t in have:
            continue
        r = engine.raw_rec(t)
        if r is not None:
            r = dict(r, extra=True)
            extras.append(r)
    spy = engine.raw_rec(dq.holder_of("SPY"))
    return {"dates": list(u["dates"]), "stocks": stocks, "extras": extras, "watch": watch,
            "spy": spy["px"] if spy else [None] * len(u["dates"]),
            "spyO": spy["o"] if spy else [None] * len(u["dates"]),
            "drawdowns": _drawdowns()}


def _drawdowns():
    try:
        import dataset_query as _dq
        return derivations.drawdowns(ds=_dq._load())
    except Exception:
        return []


def fingerprint():
    """(short hash, built-at) of the world matrix: its json's sha256 (the slots, every record's row and the cube it names - a rebuild
    always changes it) and the json's mtime (written after the cube)."""
    import world
    man = world.matrix_json(dq.SIZE, dq.SET)                       # the matrix's json, naming its cube, where this code's world is (world.location)
    h = hashlib.sha256(fileio.read_bytes(man)).hexdigest()[:12]
    mt = dt.datetime.fromtimestamp(fileio.stat(man).st_mtime).strftime("%Y-%m-%d %H:%M")
    return h, mt


if __name__ == "__main__":   # smoke: shape + a few invariants against the raw dataset
    import time
    t0 = time.time()
    D = load()
    n = len(D["dates"])
    ok = (all(len(s["px"]) == n and len(s["vol"]) == n and len(s["mfm"]) == n for s in D["stocks"])
          and len(D["spy"]) == n and any(v is not None for v in D["spy"]))
    aapl = next((s for s in D["stocks"] if s["t"] == dq.holder_of("AAPL")), None)   # a record's key is its permanent id
    print(f"{len(D['stocks'])} stocks, {len(D['extras'])} extras, {n} dates {D['dates'][0]}..{D['dates'][-1]}, "
          f"AAPL last close {aapl['px'][-1] if aapl else None}, spy last {D['spy'][-1]}, fingerprint {fingerprint()}, {time.time() - t0:.1f}s")
    print("PASS" if ok and aapl and aapl["px"][-1] else "FAIL")
