# -*- coding: utf-8 -*-
"""THE PROVING WORLD (2026-10-31, the proving rule: the full suite on a frozen world, a push proving the steps it touches). A
proving instance - the suite's server, the gate's, the standing proving server - reads the machine's data as it stood at one moment and
writes only its own:

  the moment   the end of the world's last candle, derived from the world on each ask - never a stamp handed in: every run between two
               world builds stands at the same moment and reads one world; the next build moves it
  the clock    ORCHARD_NOW pins exchange_time.now there: every read is cut at it, nothing is asked of the archive or a feed, the
               machine's files are read as they are (exchange_time.frozen)
  its kept     ORCHARD_KEPT = PROVING/kept: the trees, the group and lineage tables, the engine's kept runs, computed and
               kept across runs (each keyed by what it read, so a later moment reuses what still holds). The machine's
               content-addressed co-move files (a tree, a name registry: the file's name is the key of the content it was built from)
               are linked in - one file, two names; a proving instance never rewrites one, it writes a new key beside it

  the standing server   the dev checkout's code as a proving instance on PORT, kept warm by the supervisor and started again on a code
               change and when the world is rebuilt (standing_env: made at each start); suite.py --standing runs steps on it

  python app/proving.py                  the frozen moment
  python app/proving.py --standing-env   the standing server's environment as JSON (its state written afresh, the shared trees linked)
  python app/proving.py --selftest       the rig
"""
import os
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "library"))   # THE one hop: app -> library
import env as _env                                               # before any native library: OpenBLAS reads its thread count as it loads (env.py)

import paths

KEPT = paths.PROVING / "kept"
STANDING = paths.PROVING / "standing"               # the standing proving server's own state
PORT = 8780                                         # the standing proving server (its compute children N+1 .. N+3)
HALTED = "a_halted_book"                            # the halted book a proving instance stands on (prepare): the Books pane's step offers it resume, never pause


def moment():
    """The frozen moment (epoch ms): the end of the world's last candle - the world lays only the candles its records reach (world.build_matrix,
    candles.reached_through), so it is the end of the last candle the records reached when the world was laid."""
    import dataset_query as dq
    return int(dq._load()["matrix"]["ends"][-1]) // 1_000_000


def env(base=None, at=None):
    """A proving instance's environment: base (default this process's) pinned at `at` (epoch ms: an earlier moment the instance stands at,
    refused unless it stands - stands) or, with none named, the moment; its kept root the proving home's, no feed key (an ask it should
    never make fails loudly instead of fetching). THE ONE ENTRY for an instance at a moment: the suite's server, the standing server, the
    moment rig's two, a research server."""
    out = dict(os.environ if base is None else base)
    out["ORCHARD_NOW"] = str(moment() if at is None else stands(int(at)))
    out["ORCHARD_KEPT"] = str(KEPT)
    out.pop("POLYGON_API_KEY", None)
    return out


def stands(at):
    """AN INSTANCE STANDS AT A MOMENT THE MACHINE'S DATA CAN BE CUT AT EXACTLY (THE INSTANCE'S MOMENT BOUNDS EVERY READ) -> at (epoch ms),
    or ValueError in words: inside the world (after its first candle's end, never past its last's: a later moment has nothing the
    world's end has not), and begun by no candle of a size the store holds that ends after it - the store keeps a candle as it was last
    asked, so one straddling the moment would hand the instance what came into it after; at such a moment every store read and every cube
    is cut whole. The world's last candle end stands by construction."""
    import dataset_query as dq
    import candle_store as cs
    import exchange_time as XT
    mx = dq._load()["matrix"]
    first, last = int(mx["ends"][0]) // 1_000_000, int(mx["ends"][-1]) // 1_000_000
    if not first <= int(at) <= last:
        raise ValueError("an instance stands inside the world: %s lies outside its candles' ends %s .. %s" % (XT.wall(int(at) * 1_000_000), XT.wall(first * 1_000_000), XT.wall(last * 1_000_000)))
    cal = XT.Calendar.xnys()
    for size in cs.sizes():
        sp = XT.span(cal, int(at) * 1_000_000, size)
        if sp is not None and int(sp[0]) < int(at) * 1_000_000:
            raise ValueError("an instance stands where no stored candle straddles its moment: the %s candle %s .. %s holds %s" % (size, XT.wall(int(sp[0])), XT.wall(int(sp[1])), XT.wall(int(at) * 1_000_000)))
    return int(at)


def prepare(state, at):
    """A proving server's throwaway state, written afresh: copies of the machine's saved strategies (a person's and the machine's halves), mixes, watchlist and books (a test's save or book never reaches them), its own machine ring. -> the environment that names them."""
    state = Path(state)
    state.mkdir(parents=True, exist_ok=True)
    strat, mixes, bdefs = state / "strategies.json", state / "mixes.json", state / "books_defs"
    strat.write_text(paths.STRATEGIES.read_text(encoding="utf-8") if paths.STRATEGIES.exists() else "{}\n", encoding="utf-8")
    its = paths.machine_made(strat)
    its.write_text(paths.STRATEGIES_MACHINE.read_text(encoding="utf-8") if paths.STRATEGIES_MACHINE.exists() else "{}\n", encoding="utf-8")
    mixes.write_text(paths.MIXES.read_text(encoding="utf-8") if paths.MIXES.exists() else "{}\n", encoding="utf-8")
    lns = state / "lines.json"
    if paths.LINES.exists():
        lns.write_text(paths.LINES.read_text(encoding="utf-8"), encoding="utf-8")
    elif lns.exists():
        lns.unlink()
    bdefs.mkdir(parents=True, exist_ok=True)
    for f in bdefs.glob("*.json"):
        f.unlink()
    for f in paths.BOOKS.glob("*.json"):
        (bdefs / f.name).write_bytes(f.read_bytes())
    halted_book(state, bdefs, at)
    wl = state / "watchlist.txt"
    wl.write_text(paths.WATCHLIST.read_text(encoding="utf-8") if paths.WATCHLIST.exists() else "", encoding="utf-8")
    return {"ORCHARD_STATE": str(state), "ORCHARD_STRATEGIES": str(strat), "ORCHARD_MIXES": str(mixes), "ORCHARD_LINES": str(lns), "ORCHARD_BOOKS": str(bdefs), "ORCHARD_WATCHLIST": str(wl),
            "ORCHARD_RING": str(state / "ring_machine")}


def halted_book(state, bdefs, at):
    """A HALTED BOOK OF ITS OWN (2026-12-11, WHAT A BOOK TAKES IS ITS STATE'S FACT): the first of the copied definitions again, named HALTED and
    in sim, its ledger written afresh under the instance's state (ledger.append, the one writer) as one halt record - so the Books pane's
    step sees a halted book served and drawn without any book of the machine's being touched. No copied definition: no halted book (the step
    says none was served). The halt is a label: it carries the day a book that has closed none stands at, at the instance's moment (the
    trader's rule) - the newest day ended by the first open after it. `at`: that moment, epoch ms, handed in by the caller who has the world
    (this reads none)."""
    import json
    import shutil
    import exchange_time as XT
    import ledger
    held = paths.books_dir(state) / HALTED
    if held.exists():
        shutil.rmtree(held)
    defs = sorted(bdefs.glob("*.json"))
    if not defs:
        return
    d = json.loads(defs[0].read_text(encoding="utf-8"))
    (bdefs / (HALTED + ".json")).write_text(json.dumps(dict(d, name=HALTED, mode="sim")), encoding="utf-8")
    cal = XT.Calendar.xnys()
    stood = XT.newest_ended(cal, XT.next_session(cal, int(at) * 1_000_000)[0])
    ledger.append(str(paths.books_dir(state)), HALTED, {"t": stood, "kind": "halt", "reason": "the proving instance's halted book: resume it from the pane"})


def code_stamp(root):
    """The code a server runs, named: every app/ and library/ .py file's name and modification time, hashed - a server's own at its start,
    the checkout's now; equal when the server runs the checkout as it stands."""
    import hashlib
    h = hashlib.sha1()
    for d in ("app", "library"):
        for p in sorted((Path(root) / d).glob("*.py")):
            h.update(("%s/%s %d\n" % (d, p.name, p.stat().st_mtime_ns)).encode())
    return h.hexdigest()[:16]


def standing_env(root, log=print):
    """The standing proving server's environment, made at each of its starts: pinned at the moment as it is now, its kept root the proving
    home's (the shared trees linked in), its state written afresh."""
    out = env({})
    link_shared(log)
    out.update(prepare(STANDING, int(out["ORCHARD_NOW"])))   # the moment the instance is pinned at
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
        if nm.startswith(comove._CONTENT_KINDS) and nm not in have:
            try:
                os.link(src / nm, dst / nm)
                n += 1
            except FileExistsError:                     # linked meanwhile by another proving server's start: the state wanted
                pass
    log("the proving kept root: %d content-addressed co-move files linked in (%d there before)" % (n, len(have)))
    return n


TREES_S = 3600                                       # how long a whole suite's warm-up waits on one ask: the first read of every moment's tree on new facts took 1,453 s of the machine (2026-11-05)


def warm(port, log=print, whole=False):
    """What the world steps read, asked of a proving server before the steps run (2026-10-24; here since 2026-10-31, one list for the
    suite's own server and the standing server, which asks it of itself once it listens): the world set's dollar volume and return
    at the last kept day's close (the page's cursor on a kept day is its 1-day slot's end, the session's close - not the candle's end at
    midnight: the ask must carry the step's own `b` or the server's cache never serves the step), its tree over the clustering window,
    the S&P beta ranking and derive at the ranked-baskets step's cursor (the close 60 kept days back). Each ask lands in the server's own memory (the facts tables) or on disk (the tree), where the steps find it;
    a failure is logged, never fatal - the step will say so itself. `whole`: the whole suite's run also makes the trees its steps read through every moment of the S&P (2026-11-05, the nightly red at its cap): a fix that moves who was in a set
    makes every moment's tree anew, the first whole suite on it paid 3,970 of them inside its clock, and a cap only says a run has hung. On trees already kept these two asks only read them."""
    import json
    import urllib.request
    import urllib.parse
    import dataset_query as dq
    import world
    t0 = time.time()
    with urllib.request.urlopen("http://127.0.0.1:%d/proving" % port, timeout=60) as r:
        at = int(json.loads(r.read())["now"])                    # THE MOMENT THE SERVER STANDS AT, its own word: the asks are its, at its moment
    for what, path in warm_asks(world.held_through(dq._load()["matrix"], at * 1_000_000), whole):
        t1 = time.time()
        try:
            with urllib.request.urlopen("http://127.0.0.1:%d%s&job=warm-%s" % (port, path, urllib.parse.quote(what)), timeout=TREES_S if whole else 900) as r:
                n = len(r.read())
            log("warm %s: %d B in %.0f s" % (what, n, time.time() - t1))
        except Exception as ex:
            log("warm %s: %s" % (what, str(ex)[:120]))
    log("warm the server: %.0f s" % (time.time() - t0))


def warm_asks(mx, whole):
    """What warm asks of a server, in order: [(what, its path)]."""
    import exchange_time as XT
    closes = XT.closes_at(XT.Calendar.xnys(), [mx["starts"][-1], mx["starts"][-60]])   # THE STEP'S MOMENT: the page's cursor on a kept slot is its session's close - the calendar's own answer (the warm asks there, or the server's cache, keyed on b, never serves the step)
    b_last, b_rank = int(closes[0]) // 1_000_000, int(closes[1]) // 1_000_000
    asks = [("the world's dollar volume", "/derive?name=dollarvol&set=world&b=%d&win=-21&res=1D" % b_last),
            ("the world's return", "/derive?name=return&set=world&b=%d&win=-21&res=1D" % b_last),
            ("the world's tree", "/world?set=world&win=126&res=1D&b=%d" % b_last),
            ("the world's territory scores", "/gderive?name=dollarvol&kind=tree&swin=-126&sres=1D&sb=%d&b=%d&win=-21&set=world&res=1D" % (b_last, b_last)),   # the tiling of the tree's boxes (a warm treemap step IS the territory scores): the world-universe step read it cold - 125, 170, 181 s in three gates against a 180 s budget (2026-10-27)
            ("the S&P beta ranking", "/ranking?set=sp500&as_of=%d&measure=beta&window=21&res=1D" % b_rank),
            ("the S&P beta derive", "/derive?name=beta&set=sp500&b=%d&win=-21&res=1D" % b_rank)]
    if whole:
        as_of = int(mx["ends"][-1]) // 1_000_000
        asks += [("the S&P's trees over %d candles" % n, "/superclusters?set=sp500&as_of=%d&window=%d&res=1D" % (as_of, n)) for n in (126, 63)]
    return asks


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
    import candle_store as cs_
    real_sizes = cs_.sizes
    try:
        m = moment()
        e = env({"POLYGON_API_KEY": "x", "PATH": "p"})
        cs_.sizes = lambda *a_, **k_: ["1D", "1m"]                  # the store's sizes: a moment stands where none of their candles straddles it
        e_at = env({}, at=1_793_332_800_000)                         # the first candle's end: Friday 2026-10-30 00:00 New York
        refused = []
        for bad in (1_793_332_800_000 - 86_400_000, 1_793_419_200_000 + 86_400_000, 1_793_376_000_000):   # before the first end, past the last, Friday noon (inside its day candle and a minute's)
            try:
                env({}, at=bad)
            except ValueError as ex:
                refused.append(str(ex)[:40])
    finally:
        dq._load = real_load
        cs_.sizes = real_sizes
    c0 = e_at["ORCHARD_NOW"] == "1793332800000" and len(refused) == 3
    print(("PASS " if c0 else "FAIL ") + "an instance stands at a named earlier moment inside the world where no stored candle straddles it; outside the world, or inside a stored candle, it is refused in words", refused)
    ok &= c0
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
    with tempfile.TemporaryDirectory() as td:
        root = Path(td) / "checkout"
        (root / "app").mkdir(parents=True)
        (root / "library").mkdir()
        (root / "books").mkdir()
        (root / "books" / "b1.json").write_text("{}")
        was_books, paths.BOOKS = paths.BOOKS, root / "books"
        was_its, paths.STRATEGIES_MACHINE = paths.STRATEGIES_MACHINE, root / "its.json"   # the machine's half of the saved list, as the machine holds it
        paths.STRATEGIES_MACHINE.write_text('{"made by the machine": {}}', encoding="utf-8")
        f = root / "library" / "x.py"
        f.write_text("x = 1\n")
        s1, s1b = code_stamp(root), code_stamp(root)
        os.utime(f, ns=(f.stat().st_atime_ns, f.stat().st_mtime_ns + 1_000_000_000))
        s2 = code_stamp(root)
        st = Path(td) / "state"
        (st / "books_defs").mkdir(parents=True)
        (st / "books_defs" / "made_by_a_test.json").write_text("{}")
        e2 = prepare(st, 1_793_376_000_000)                     # a moment by construction: Friday 2026-10-30 12:00 New York, inside its session
        paths.BOOKS, paths.STRATEGIES_MACHINE = was_books, was_its
        import json
        import ledger as _L
        halted_ = _L.replay(HALTED, 1, _L.read(str(paths.books_dir(st)), HALTED))
        halt_t = _L.read(str(paths.books_dir(st)), HALTED)[0]["t"]   # the first open after Friday noon is Monday's; the newest day ended by it is Friday 2026-10-30
        made_ = json.loads((st / "books_defs" / (HALTED + ".json")).read_text(encoding="utf-8"))
        c3 = (s1 != s2 and s1 == s1b and sorted(p.name for p in (st / "books_defs").glob("*.json")) == [HALTED + ".json", "b1.json"]
              and halted_.status == "halted" and "resume" in _L.takes(halted_.status) and made_ == {"name": HALTED, "mode": "sim"} and len(_L.read(str(paths.books_dir(st)), HALTED)) == 1 and halt_t == "2026-10-30"
              and Path(e2["ORCHARD_STRATEGIES"]).exists() and json.loads(paths.machine_made(e2["ORCHARD_STRATEGIES"]).read_text(encoding="utf-8")) == {"made by the machine": {}} and Path(e2["ORCHARD_MIXES"]).exists() and Path(e2["ORCHARD_WATCHLIST"]).parent == st and e2["ORCHARD_STATE"] == str(st))
    print(("PASS " if c3 else "FAIL ") + "the code a server runs is named by its files' times (a file touched: another name); a proving server's state is written afresh (a book a test made is gone, the checkout's books copied, the saved lists copied - a person's strategies and the machine's half beside them, a halted book of its own made from the first, its ledger one halt labelled with the day the handed moment stands at)", halt_t)
    ok &= c3
    import exchange_time as XT
    cal = XT.Calendar.xnys()
    a_, b_ = XT.stretches(cal, [("2026-01-05", "2026-06-30")])[0]
    import timeline as TL
    sp_ = XT.spans(cal, a_, b_, XT.size_named(1, "day"), TL.SESSION)
    mx_ = {"starts": [x for x, _y in sp_], "ends": [y for _x, y in sp_]}
    some_, all_ = warm_asks(mx_, False), warm_asks(mx_, True)
    c4 = all_[:len(some_)] == some_ and len(all_) == len(some_) + 2 and all("/superclusters?" in p_ and ("as_of=%d&" % (mx_["ends"][-1] // 1_000_000)) in p_ for _w, p_ in all_[len(some_):]) and not any("/superclusters?" in p_ for _w, p_ in some_)
    print(("PASS " if c4 else "FAIL ") + "a whole suite's warm-up asks what a part of one does and then the trees through every moment, at the world's last candle end; a part of one asks no tree", [w_ for w_, _p in all_][len(some_):])
    ok &= c4
    print("RESULT:", "ALL PASS" if ok else "FAIL")
    return ok


if __name__ == "__main__":
    if "--selftest" in sys.argv:
        sys.exit(0 if _selftest() else 1)
    if "--standing-env" in sys.argv:
        import json
        print(json.dumps(standing_env(HERE.parent, log=lambda *_: None)))
        sys.exit(0)
    print("the frozen moment:", moment())
