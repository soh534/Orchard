# -*- coding: utf-8 -*-
"""THE PROVING WORLD (2026-10-31: the full suite on a frozen world, a push proving the steps it touches). A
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

  an instance  Instance(at, state=, made=): serve.py on a port the system gives, pinned at `at`, its state made by prepare (a throwaway
               copy of the machine's lists: the moment rig's two) or bench (a research bench's, kept and empty when first made: app/research.py)

  the standing server   the dev checkout's code as a proving instance on PORT, kept warm by the supervisor and started again on a code
               change and when the world is rebuilt (standing_env: made at each start); suite.py --standing runs steps on it

  python app/proving.py                  the frozen moment
  python app/proving.py --standing-env   the standing server's environment as JSON (its state written afresh, the shared trees linked)
  python app/proving.py --selftest       the rig
"""
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "library"))   # THE one hop: app -> library
import env as _env                                               # before any native library: OpenBLAS reads its thread count as it loads (env.py)

import paths
import settings
import scratch
import supervisor_doing as SD

KEPT = paths.PROVING_KEPT
STANDING = paths.PROVING / "standing"               # the standing proving server's own state
PORT = 8780                                         # the standing proving server (its compute children N+1 .. N+3)
HALTED = "a_halted_book"                            # the halted book a proving instance stands on (prepare): the Books pane's step offers it resume, never pause


def moment():
    """The frozen moment (epoch ms): the end of the world's last candle - the world lays only the candles its records reach (world.build_matrix,
    candles.reached_through), so it is the end of the last candle the records reached when the world was laid."""
    import dataset_query as dq
    return int(dq._load()["matrix"]["ends"][-1]) // 1_000_000


HOURS_KEPT = "4"                                                # A PROVING INSTANCE'S RING KEEPS FOUR HOURS: its frames are the suite's browser's, read by its ring steps and kept by a red step (suite.keep_red) - a run's length and more


def env(base=None, at=None):
    """A proving instance's environment: base (default this process's) pinned at `at` (epoch ms: an earlier moment the instance stands at,
    refused unless it stands - stands) or, with none named, the moment; its kept root the proving home's, no feed key (an ask it should
    never make fails loudly instead of fetching). THE ONE ENTRY for an instance at a moment: the suite's server, the standing server, the
    moment rig's two, a research server."""
    out = dict(os.environ if base is None else base)
    out["ORCHARD_NOW"] = str(moment() if at is None else stands(int(at)))
    out["ORCHARD_KEPT"] = str(KEPT)
    out = settings.without(out)                                  # no setting of the machine: no feed key, no filings contact, no address but this computer, no remote followed
    out["RECORDING_HOURS"] = HOURS_KEPT                       # and the ring's length its own, as its ring's place is (named): it records the suite's browser, not a person
    out.pop(SD.YIELDS, None)                                     # an instance yields only where its state's maker names it (bench), never by what its starter's environment held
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
    """A proving server's throwaway state, written afresh: copies of the machine's saved strategies (the user's and the machine's halves), mixes, watchlist and books (a test's save or book never reaches them), its own machine ring. -> the environment that names them."""
    state = Path(state)
    state.mkdir(parents=True, exist_ok=True)
    e = named(state)
    strat, mixes, bdefs, lns, wl = Path(e["ORCHARD_STRATEGIES"]), Path(e["ORCHARD_MIXES"]), Path(e["ORCHARD_BOOKS"]), Path(e["ORCHARD_LINES"]), Path(e["ORCHARD_WATCHLIST"])
    strat.write_text(paths.STRATEGIES.read_text(encoding="utf-8") if paths.STRATEGIES.exists() else "{}\n", encoding="utf-8")
    its = paths.machine_made(strat)                               # the machine's half of the list, beside the copy of the user's (WHO MADE A SAVED STRATEGY): derived from the copy's place, never the real one
    its.write_text(paths.STRATEGIES_MACHINE.read_text(encoding="utf-8") if paths.STRATEGIES_MACHINE.exists() else "{}\n", encoding="utf-8")
    mixes.write_text(paths.MIXES.read_text(encoding="utf-8") if paths.MIXES.exists() else "{}\n", encoding="utf-8")
    if paths.LINES.exists():                                       # the user's saved lines, as the machine has them; the shipped ones are this code's
        lns.write_text(paths.LINES.read_text(encoding="utf-8"), encoding="utf-8")
    elif lns.exists():
        lns.unlink()
    bdefs.mkdir(parents=True, exist_ok=True)
    for f in bdefs.glob("*.json"):
        f.unlink()
    for f in paths.BOOKS.glob("*.json"):
        (bdefs / f.name).write_bytes(f.read_bytes())
    halted_book(state, bdefs, at)
    wl.write_text(paths.WATCHLIST.read_text(encoding="utf-8") if paths.WATCHLIST.exists() else "", encoding="utf-8")
    return e


def named(state):
    """The files a proving instance's state names, in its environment: its saved lists, mixes, lines, books, watchlist and ring - one definition
    for every kind of state (prepare's copies, bench's bench)."""
    state = Path(state)
    return {"ORCHARD_STATE": str(state), "ORCHARD_STRATEGIES": str(state / "strategies.json"), "ORCHARD_MIXES": str(state / "mixes.json"), "ORCHARD_LINES": str(state / "lines.json"),
            "ORCHARD_BOOKS": str(state / "books_defs"), "ORCHARD_WATCHLIST": str(state / "watchlist.txt"), "ORCHARD_RING": str(state / "ring_machine")}


def bench(state, at=None):
    """A RESEARCH BENCH'S STATE, KEPT (app/research.py): nothing learned after the instance's now exists there, and every saved strategy, mix and
    line on the machine was made after it knowing what came after - so none is copied in. Made once, empty: the user's half of the saved list and the
    machine's beside it hold nothing until the agent saves, no mix, no saved line (the shipped ones are the code's), no watchlist, no book (a
    halted book is the suite's fixture, not a bench's); never rewritten - what the agent saved stays between runs. AN INSTANCE ON A BENCH'S
    STATE YIELDS TO THE SUPERVISOR'S RUNS (supervisor_doing.YIELDS: its server starts no work while a gate, a landing or the nightly runs, and
    says so to whoever asks). -> the environment that names it."""
    e = dict(named(state), **{SD.YIELDS: "1"})
    Path(state).mkdir(parents=True, exist_ok=True)
    Path(e["ORCHARD_BOOKS"]).mkdir(parents=True, exist_ok=True)
    for k in ("ORCHARD_STRATEGIES", "ORCHARD_MIXES"):
        if not Path(e[k]).exists():
            Path(e[k]).write_text("{}\n", encoding="utf-8")
    if not Path(e["ORCHARD_WATCHLIST"]).exists():
        Path(e["ORCHARD_WATCHLIST"]).write_text("", encoding="utf-8")
    return e


def ask(port, path, body=None, headers=None, timeout=1200, log=print):
    """One ask of an instance on this machine -> (status, the reply's bytes, seconds); a reply still computing is asked again until it is not (for
    at most `timeout`); a reply saying the instance waits on the supervisor's run (serve.py _yielded) is asked again until it does not, its
    words said in one line each time they change (the wait is the run's, never counted against `timeout`)."""
    import json
    import urllib.error
    import urllib.request
    t0, said, waited = time.time(), None, 0.0
    while True:
        req = urllib.request.Request("http://127.0.0.1:%d%s" % (port, path), data=body, headers=dict(headers or {}), method="POST" if body is not None else "GET")
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                code, got = r.status, r.read()
        except urllib.error.HTTPError as ex:
            code, got = ex.code, ex.read()
        except Exception as ex:
            return 0, ("no reply: %s" % ex).encode(), time.time() - t0
        try:
            j = json.loads(got)
        except Exception:
            j = None
        if code == 503 and isinstance(j, dict) and isinstance(j.get("waiting"), dict):
            if j.get("error") != said:
                log(j.get("error"))
                said = j.get("error")
            time.sleep(SD.KEEP_S)
            waited += SD.KEEP_S
            continue
        still = code == 200 and isinstance(j, dict) and j.get("computing") is True
        if not still or time.time() - t0 - waited > timeout:
            return code, got, time.time() - t0
        time.sleep(3.0)


class Instance:
    """AN INSTANCE STANDING AT A MOMENT, ONE DEFINITION (the moment rig's two, a research bench, a judgment's end): serve.py on a port the
    system gives (so never live's, dev's, the standing proving server's, the gate's or the suite's), pinned at `at` (env), its state made by
    `made` (prepare: a throwaway copy of the machine's lists; bench: a research bench's, kept) in `state` (None: a throwaway folder, removed
    with the instance). `detached`: it outlives the process that stood it (a research bench), stopped by its proc (stop_proc)."""

    def __init__(self, at, log=print, state=None, made=None, detached=False):
        import procs
        import suite
        self.throwaway = state is None
        if detached and self.throwaway:
            raise ValueError("a detached instance outlives the process that stood it, so it stands on a state it is given: a throwaway one is that process's scratch and ends with it")
        self.state = Path(scratch.folder(prefix="orchard-moment-")) if self.throwaway else Path(state)
        e = env(at=at)
        link_shared(log)
        e.update((made or prepare)(self.state, int(e["ORCHARD_NOW"])))
        e["PYTHONIOENCODING"] = "utf-8"
        self.log_path = self.state / "server.log"
        self.slog = open(self.log_path, "ab")
        flags = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0) | (getattr(subprocess, "DETACHED_PROCESS", 0) if detached else 0)
        self.p = subprocess.Popen([sys.executable, str(HERE / "serve.py"), "0", "--verify", "--no-reload"], cwd=str(HERE), env=e, stdout=self.slog,
                                  stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, creationflags=flags)
        got = suite.listener_of(procs.of(self.p.pid), None, secs=300, gone=lambda: self.p.poll() is not None)
        if got is None or not suite.wait_up(got[0], secs=300):
            self.slog.flush()
            said = self.log_path.read_text(encoding="utf-8", errors="replace").splitlines()[-25:]    # WHAT A PERSON READS OF IT: the error carries its log's end, for a throwaway state ends with this instance
            self.stop()
            raise RuntimeError("the instance at %d did not answer; its log's last lines:\n%s" % (at, "\n".join(said)))
        self.port = got[0]
        self.proc = procs.said(procs.of(self.p.pid))
        if detached:
            self.slog.close()                                    # its log is the instance's now: this process lets go of it

    def ask(self, path, body=None, headers=None, log=print):
        return ask(self.port, path, body, headers, log=log)

    def stop(self):
        import suite
        try:
            suite.stop_whole(self.p)
        finally:
            self.slog.close()
            if self.throwaway:
                shutil.rmtree(self.state, ignore_errors=True)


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
    """Link the machine's content-addressed co-move files (the machine's kept root, named: paths.MACHINE_KEPT) into the proving kept root - those
    not there yet. Returns the count linked. Any process may run it: it reads the machine's kept root and writes the proving one alone."""
    import comove
    src = paths.MACHINE_KEPT / comove.CACHE_DIR.name
    dst = KEPT / comove.CACHE_DIR.name
    if src.resolve() == dst.resolve():
        raise RuntimeError("the machine's kept root is the proving one (%s): nothing to link" % src)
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
    the S&P beta ranking and derive at the ranked-baskets step's cursor (the close 60 kept days back). Each ask lands in the server's own memory (the facts tables) or on disk (the tree), where the steps find it.
    AN ASK THAT ANSWERS NO ANSWER IS A FAILURE OF THE RUN (2026-12-15: the S&P beta ranking answered a 500 in twenty runs, each printed and passed over, each ALL PASS): the server asked
    what a page asks, and an error there is the page's error. -> [(what, the server's own words)] for every ask that did not answer, logged as it comes; the run reads them as its failures.
    `whole`: the whole suite's run also makes the trees its steps read through every moment of the S&P (2026-11-05, the nightly red at its cap): a fix that moves who was in a set
    makes every moment's tree anew, the first whole suite on it paid 3,970 of them inside its clock, and a cap only says a run has hung. On trees already kept these two asks only read them."""
    import json
    import urllib.request
    import urllib.parse
    import dataset_query as dq
    import world
    t0 = time.time()
    with urllib.request.urlopen("http://127.0.0.1:%d/proving" % port, timeout=60) as r:
        at = int(json.loads(r.read())["now"])                    # THE MOMENT THE SERVER STANDS AT, its own word: the asks are its, at its moment
    missed = []
    for what, path in warm_asks(world.held_through(dq._load()["matrix"], at * 1_000_000), whole):
        t1 = time.time()
        try:
            with urllib.request.urlopen("http://127.0.0.1:%d%s&job=warm-%s" % (port, path, urllib.parse.quote(what)), timeout=TREES_S if whole else 900) as r:
                n = len(r.read())
            log("warm %s: %d B in %.0f s" % (what, n, time.time() - t1))
        except Exception as ex:
            words = _answered(ex)
            missed.append((what, words))
            log("FAIL warm %s: %s (%s)" % (what, words, path))
    log("warm the server: %.0f s" % (time.time() - t0))
    return missed


def _answered(ex):
    """What an ask that did not answer says: the server's own words when it answered an error ({"error": ...}), else the failure itself."""
    import json
    import urllib.error
    if isinstance(ex, urllib.error.HTTPError):
        body = ex.read().decode("utf-8", "replace")
        try:
            return "HTTP %d: %s" % (ex.code, json.loads(body)["error"])
        except (ValueError, KeyError, TypeError):
            return "HTTP %d: %s" % (ex.code, body[:600])
    return "%s: %s" % (type(ex).__name__, ex)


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
    import scratch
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
        e = env({"POLYGON_API_KEY": "x", "SEC_CONTACT": "y", "APP_ADDRESS": "0.0.0.0", "UPDATES_FROM": "origin", "RECORDING_HOURS": "9", "PATH": "p"})   # a starter holding every setting of the machine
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
    c1 = (m == last and e["ORCHARD_NOW"] == str(m) and e["ORCHARD_KEPT"] == str(KEPT) and "POLYGON_API_KEY" not in e and "SEC_CONTACT" not in e and e["PATH"] == "p"
          and "APP_ADDRESS" not in e and "UPDATES_FROM" not in e and e["RECORDING_HOURS"] == HOURS_KEPT == "4")
    print(("PASS " if c1 else "FAIL ") + "the moment is the world's last candle end; the environment pins it, moves the kept root, drops the machine's settings (the feed key, the filings contact, the address, the remote) and names its ring's own hours", m, last)
    ok &= c1
    was_k, was_m = KEPT, paths.MACHINE_KEPT
    with scratch.block() as td:
        src = Path(td) / "machine" / comove.CACHE_DIR.name
        src.mkdir(parents=True)
        for nm in ("wtree_aaaa.json", "names_bbbb.json", "chains_cccc.json"):
            (src / nm).write_text("{}")
        KEPT = Path(td) / "proving"
        paths.MACHINE_KEPT = src.parent
        try:
            n1 = link_shared(log=lambda *_: None)
            n2 = link_shared(log=lambda *_: None)
            d = KEPT / comove.CACHE_DIR.name
            same = os.path.samefile(src / "wtree_aaaa.json", d / "wtree_aaaa.json") and os.path.samefile(src / "names_bbbb.json", d / "names_bbbb.json")
            c2 = n1 == 2 and n2 == 0 and same and not (d / "chains_cccc.json").exists()
        finally:
            KEPT, paths.MACHINE_KEPT = was_k, was_m
    print(("PASS " if c2 else "FAIL ") + "the trees and registries linked once (one file, two names), the chains (mutable memory) never; a second pass links nothing")
    ok &= c2
    with scratch.block() as td:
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
    print(("PASS " if c3 else "FAIL ") + "the code a server runs is named by its files' times (a file touched: another name); a proving server's state is written afresh (a book a test made is gone, the checkout's books copied, the saved lists copied - the user's strategies and the machine's half beside them, a halted book of its own made from the first, its ledger one halt labelled with the day the handed moment stands at)", halt_t)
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
    # A WARM-UP'S ASK THAT ANSWERS AN ERROR IS A FAILURE OF THE RUN: a hand server standing at the hand world's last candle end answers every ask but the ranking, which answers a 500 in its own words
    import http.server
    import threading
    said_ = "RuntimeError: a reading must give the reason for every name it has no value for, and none for a value: no reason for BE@2018-07-25"

    class _Hand(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            if self.path.startswith("/proving"):
                code, body = 200, {"now": int(mx_["ends"][-1]) // 1_000_000}
            elif self.path.startswith("/ranking"):
                code, body = 500, {"error": said_}
            else:
                code, body = 200, {"ok": True}
            raw = json.dumps(body).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def log_message(self, *a_):
            pass
    hand_srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Hand)
    threading.Thread(target=hand_srv.serve_forever, daemon=True).start()
    lines_w = []
    dq._load = lambda: {"matrix": {"starts": np.array(mx_["starts"], dtype=np.int64), "ends": np.array(mx_["ends"], dtype=np.int64)}}
    try:
        missed_w = warm(hand_srv.server_address[1], log=lines_w.append)
    finally:
        dq._load = real_load
        hand_srv.shutdown()
        hand_srv.server_close()
    c6 = (missed_w == [("the S&P beta ranking", "HTTP 500: " + said_)] and sum(1 for x_ in lines_w if x_.startswith("FAIL warm the S&P beta ranking: HTTP 500: " + said_)) == 1
          and sum(1 for x_ in lines_w if " B in " in x_) == len(some_) - 1)
    print(("PASS " if c6 else "FAIL ") + "A WARM-UP'S ASK THAT ANSWERS AN ERROR IS A FAILURE OF THE RUN: warm returns it named, with the server's own words, and says it as a FAIL; every other ask answered", missed_w, lines_w)
    ok &= c6
    with scratch.block() as td:
        b_ = Path(td) / "bench"
        eb = bench(b_)
        first = {k: (Path(v).read_text(encoding="utf-8") if Path(v).is_file() else sorted(os.listdir(v)) if Path(v).is_dir() else None) for k, v in eb.items() if k in named(b_) and k != "ORCHARD_STATE"}
        Path(eb["ORCHARD_STRATEGIES"]).write_text('{"the agent saved this": {}}', encoding="utf-8")
        again = bench(b_)
        c5 = (again == eb == dict(named(b_), **{SD.YIELDS: "1"}) and set(eb) == set(e2) | {SD.YIELDS} and SD.YIELDS not in e2 and first == {"ORCHARD_STRATEGIES": "{}\n", "ORCHARD_MIXES": "{}\n", "ORCHARD_LINES": None, "ORCHARD_BOOKS": [], "ORCHARD_WATCHLIST": "", "ORCHARD_RING": None}
              and not paths.machine_made(eb["ORCHARD_STRATEGIES"]).exists() and json.loads(Path(eb["ORCHARD_STRATEGIES"]).read_text(encoding="utf-8")) == {"the agent saved this": {}})
    print(("PASS " if c5 else "FAIL ") + "A RESEARCH BENCH STARTS EMPTY AND IS KEPT: the same names as a proving state (named) and that it yields to the supervisor's runs (a copied state does not), nothing of the machine's copied - no saved strategy of either half, no mix, no saved line, no book, no watchlist; made again, what was saved there stays", first)
    ok &= c5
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
