# -*- coding: utf-8 -*-
"""THE PROVING WORLD (2026-10-31, the proving rule: the full suite on a frozen world, a push proving the steps it touches). A
proving instance - the suite's server, the gate's, the standing proving server - reads the machine's data as it stood at one moment and
writes only its own:

  the moment   the end of the world's last candle, derived from the world on each ask - never a stamp handed in: every run between two
               world builds stands at the same moment and reads one world; the next build moves it
  the clock    ORCHARD_NOW pins exchange_time.now there: every read is cut at it, nothing is asked of the archive or a feed, the
               machine's files are read as they are (exchange_time.frozen)
  its kept     ORCHARD_KEPT = PROVING/kept: the trees, the group and lineage tables, the engine's kept runs, the kept sizes' files it
               computes, kept across runs (each keyed by what it read, so a later moment reuses what still holds). The machine's
               content-addressed co-move files (a tree, a name registry: the file's name is the key of the content it was built from)
               are linked in - one file, two names; a proving instance never rewrites one, it writes a new key beside it

  python app/proving.py              the frozen moment
  python app/proving.py --selftest   the rig
"""
import os
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "library"))   # THE one hop: app -> library

import paths

KEPT = paths.PROVING / "kept"


def moment():
    """The frozen moment (epoch ms): the end of the world's last candle."""
    import dataset_query as dq
    return int(dq._load()["matrix"]["ends"][-1]) // 1_000_000


def env(base=None):
    """A proving instance's environment: base (default this process's) pinned at the moment, its kept root the proving home's, no feed
    key (an ask it should never make fails loudly instead of fetching)."""
    out = dict(os.environ if base is None else base)
    out["ORCHARD_NOW"] = str(moment())
    out["ORCHARD_KEPT"] = str(KEPT)
    out.pop("POLYGON_API_KEY", None)
    return out


def link_shared(log=print):
    """Link the machine's content-addressed co-move files into the proving kept root - those not there yet. Returns the count linked."""
    import comove
    if paths.KEPT == KEPT:
        raise RuntimeError("link_shared runs beside a proving instance, not inside one")
    src = comove.CACHE_DIR                              # this process is not a proving instance: its kept root is the machine's
    dst = KEPT / src.name
    dst.mkdir(parents=True, exist_ok=True)
    have = set(os.listdir(dst))
    n = 0
    for nm in (os.listdir(src) if src.exists() else []):
        if nm.startswith(comove._AGED_KINDS) and nm not in have:
            os.link(src / nm, dst / nm)
            n += 1
    log("the proving kept root: %d content-addressed co-move files linked in (%d there before)" % (n, len(have)))
    return n


def _selftest():
    """The moment is the world's last candle end; the environment pins it, moves the kept root and drops the feed key; a linked file is
    the machine's file under a second name (one inode), the chains (mutable memory) never linked."""
    global KEPT
    import tempfile
    import numpy as np
    import dataset_query as dq
    import comove
    ok = True
    real_load = dq._load
    hand = {"matrix": {"ends": np.array([1_793_332_800_000_000_000, 1_793_419_200_000_000_000], dtype=np.int64)}}   # a hand world: two candles, the last ending 2026-10-31 00:00 New York
    dq._load = lambda: hand
    try:
        m = moment()
        e = env({"POLYGON_API_KEY": "x", "PATH": "p"})
    finally:
        dq._load = real_load
    last = 1_793_419_200_000
    c1 = m == last and e["ORCHARD_NOW"] == str(m) and e["ORCHARD_KEPT"] == str(KEPT) and "POLYGON_API_KEY" not in e and e["PATH"] == "p"
    print(("PASS " if c1 else "FAIL ") + "the moment is the world's last candle end; the environment pins it, moves the kept root, drops the feed key", m, last)
    ok &= c1
    was_k, was_c = KEPT, comove.CACHE_DIR
    with tempfile.TemporaryDirectory() as td:
        src = Path(td) / "machine" / "comove_by_id"
        src.mkdir(parents=True)
        for nm in ("wtree_aaaa.json", "names_bbbb.json", "chains_cccc.json"):
            (src / nm).write_text("{}")
        KEPT = Path(td) / "proving"
        comove.CACHE_DIR = src
        try:
            n1 = link_shared(log=lambda *_: None)
            n2 = link_shared(log=lambda *_: None)
            d = KEPT / "comove_by_id"
            same = os.path.samefile(src / "wtree_aaaa.json", d / "wtree_aaaa.json") and os.path.samefile(src / "names_bbbb.json", d / "names_bbbb.json")
            c2 = n1 == 2 and n2 == 0 and same and not (d / "chains_cccc.json").exists()
        finally:
            KEPT, comove.CACHE_DIR = was_k, was_c
    print(("PASS " if c2 else "FAIL ") + "the trees and registries linked once (one file, two names), the chains (mutable memory) never; a second pass links nothing")
    ok &= c2
    print("RESULT:", "ALL PASS" if ok else "FAIL")
    return ok


if __name__ == "__main__":
    if "--selftest" in sys.argv:
        sys.exit(0 if _selftest() else 1)
    print("the frozen moment:", moment())
