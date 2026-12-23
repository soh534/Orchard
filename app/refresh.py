"""Keep the market data current — the ORCHESTRATOR, and the one writer of the data status.

The pipeline (each stage owns its own truth):
  ingest.sync()          the day store is complete START..newest session (researchv2/ingest.py)
  world.build()  the securities' facts and the world matrix (world.location()) from the store, when the store or a fact cache moved past them
  audit_data.run()       the data audit's verdict (audit_data.out())
The supervisor runs this as a process of its own (--process): a pass (sync -> build -> audit) at its start,
every RETRY_S and when a page load asks (main(), which never blocks). A cold machine and a machine one
session behind take the same path — the pass just has more to do, and the status shows real counts while it does.

STATUS IS DERIVED, NEVER ASSERTED (paths.STATE / data_status.json, served by /datastatus): every write reads
what IS — the store's completeness (ingest.store_status), the dataset's actual through-date, the
worker's current phase and progress, the last error with its message and time — and it is written at
every transition INCLUDING failures. A failure in sync or build lands in the status as failed-with-why;
the pass ends; the next (5 min, or a page load) starts fresh, so the retry is the cadence.
Nothing here raises to the caller: an exception is a status, not a crash.
"""

import contextlib
import datetime as _dt
import json as _json
import os as _os
import subprocess
import sys
import threading

for _stream in (sys.stdout, sys.stderr):                 # a log line must never fail a build/sync under a redirected stdout (cp1252): utf-8, replace
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass
import time as _time
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
RETRY_S = 300                                  # the refresher's cadence = how soon a failed pass is retried
RELOAD_EXIT = 3                                # 'code changed - start me again' (the supervisor's RELOAD_EXIT, the server's, the trader's)
sys.path.insert(0, str(ROOT / "library"))   # THE one hop: app -> library
import env  # noqa: E402,F401                  # before any native library, and it stands this process where its starter named it (env.stand_as)
import fileio  # noqa: E402
import paths  # noqa: E402
import settings  # noqa: E402
STATE_FILES = {"status": "data_status.json",      # THE DATA'S FACTS, derived from the store, the facts and the clock (data_status): with the work under way, what /datastatus composes (served)
               "work": "work.json",               # THE WORK UNDER WAY, this process's own memory (work_under_way): written by the one writer as it moves
               "newest": "newest_check.json",     # the newest candles against the vendor's (world.newest_differs), as last checked after a build: the supervisor's alert reads it
               "asked": "refresh_asked"}          # a page load's ask for a pass: this file's moment moving (main)


def state_file(kind):
    """A FILE OF THE REFRESH IN THE INSTANCE'S STATE, asked of paths.STATE when it is used - never bound at import: whoever stands the
    process on another state (a rig on its own folder) moves every one of them at once."""
    return paths.STATE / STATE_FILES[kind]


import exchange_time as XT                         # noqa: E402

_UNSET = object()                              # status(): "read the real value" (None is a real value: no dataset)

_w = {"lock": threading.Lock(), "pass": None, "started": None, "ended": None,
      "sync": None, "build": None, "candles": None, "error": None, "last_ok": None}


def _iso(ns):
    """A moment of the refresh's own clock face (naive local, as every moment of its status), to the second."""
    return _dt.datetime.fromtimestamp(ns / 1e9).isoformat(timespec="seconds")


class Piece:
    """ONE PIECE OF THE REFRESH'S WORK UNDER WAY (the pass, a size's universes' cube, the store's files, the saved strategies' books, one ask of
    the market's reply): what it is for a person (`work` - words for a person, never matched by code: whoever needs a piece holds its handle), when
    it began, the step it is at, and its count with the moment that count began - A RATE IS A FACT OF A COUNT, NEVER OF THE PIECE (a pass's
    second step counts from its own beginning). Born where its work begins and gone where it ends, raised or not (doing)."""

    def __init__(self, work, n, step=None, state=None):
        self.work, self.n, self.since_ns, self.step, self.state, self.count = work, n, _time.time_ns(), step, state, None

    def at(self, step, state=None):
        """Its step now, and the state of the data work it puts the status in while it runs (the pass's alone: syncing, building - the
        composed status's word while it is under way, said by the piece, never found by its words): a new step begins with no count."""
        if (step, state) != (self.step, self.state):
            self.step, self.state, self.count = step, state, None
            _moved(at_once=True)

    def said(self, done, total, unit):
        """Its count now: one that names another unit or total, or goes back, is a new count, beginning now."""
        c = self.count
        if c is None or c["unit"] != unit or c["total"] != total or done < c["done"]:
            c = {"unit": unit, "total": total, "since_ns": _time.time_ns()}
        self.count = dict(c, done=done)
        _moved(at_once=False)

    def entry(self):
        c = self.count
        return {"work": self.work, "since": _iso(self.since_ns), "step": self.step, "state": self.state,
                "count": None if c is None else {"done": c["done"], "total": c["total"], "unit": c["unit"], "since": _iso(c["since_ns"])}}


_pieces = {"lock": threading.Lock(), "list": [], "n": 0}


@contextlib.contextmanager
def doing(work, step=None, state=None):
    """A PIECE OF WORK UNDER WAY for the length of the block: in the list from its first line, out of it however the block ends. BORN WITH
    ITS STEP (and state) in its one first write: a reader of the work under way never meets a piece between its birth and what it does."""
    with _pieces["lock"]:
        _pieces["n"] += 1
        p = Piece(work, _pieces["n"], step, state)
        _pieces["list"].append(p)
    _moved(at_once=True)
    try:
        yield p
    finally:
        with _pieces["lock"]:
            _pieces["list"].remove(p)
        _moved(at_once=True)


def work_under_way():
    """THE WORK UNDER WAY, ONE ORDER FOR EVERY READER: by when each piece began, oldest first (two begun in one instant by their birth's
    order) - the face, the hover and a candidate's fill words all read it in this order and never sort it again. [] is idle."""
    with _pieces["lock"]:
        ps = sorted(_pieces["list"], key=lambda q: (q.since_ns, q.n))
    return [q.entry() for q in ps]


_writer = {"moved": threading.Event(), "thread": None, "lock": threading.Lock(), "file": threading.Lock()}


def _moved(at_once):
    """THE WORK MOVED. A piece begun, ended or stepped is written at once; a count within fileio.COUNT_EVERY by the writer's thread, never once per
    tick - and a move of the work derives nothing of the data's facts (data_status: what it reads did not move)."""
    if at_once:
        write_work()
        return
    _writer["moved"].set()
    with _writer["lock"]:
        t = _writer["thread"]
        if t is None or not t.is_alive():
            t = threading.Thread(target=_write_counts, name="the work's writer", daemon=True)
            _writer["thread"] = t
            t.start()


def _write_counts():
    while True:
        _writer["moved"].wait()
        _writer["moved"].clear()
        t0 = _time.time()
        write_work()
        _time.sleep(max(0.0, fileio.COUNT_EVERY - (_time.time() - t0)))


def write_work():
    """THE ONE ATOMIC WRITER OF THE WORK UNDER WAY: the list taken and written under one lock, so a list taken earlier is never written over
    one taken later; the file replaced whole (fileio.write_bytes: a temporary of this writer and thread, flushed and synced, then renamed over
    it), so a reader opens it before or after a write, never half written. A failure is printed, never raised."""
    try:
        with _writer["file"]:
            fileio.write_text(state_file("work"), _json.dumps(work_under_way()))
    except Exception as e:
        print(f"the work's write failed: {e}", flush=True)


def dataset_through():
    """Last session IN THE DATASET — the honest 'through' for the browser (its whole calendar is the
    manifest's dates). Read via dataset_query's mtime-keyed loader: free inside the server process."""
    try:
        import dataset_query as dq
        return dq._load()["dates"][-1]
    except Exception:
        return None


def _newest_mtime(d, keep=None):
    """Newest file mtime under a fact directory (scandir: cheap even for the 24k-file ref cache); `keep(name)`
    narrows it to the files that ARE facts (the day store's ledgers are bookkeeping, not data)."""
    newest = 0.0
    try:
        with _os.scandir(d) as it:
            for e in it:
                if keep is not None and not keep(e.name):
                    continue
                try:
                    m = e.stat().st_mtime
                except OSError:
                    continue
                if m > newest:
                    newest = m
    except OSError:
        pass
    return newest


def _is_fact_file(name):
    """A per-name record of a fact store; the folder's _checked.json is bookkeeping (WHEN a name was last checked) and
    must never rebuild the dataset (2026-09-08)."""
    return name.endswith(".json") and not name.startswith("_")


def _is_store_fact(name):
    """The split feed: the dataset applies its splits (the store is raw), so a new split must rebuild. settle.json is bookkeeping that
    changes on every pass — a rebuild trigger on it would rebuild every 5 minutes; the feed file is rewritten only when a split is new."""
    return name == "splits_feed.json"


def dataset_stale():
    """What the world must rebuild (world.stale): the facts when the store's sessions, the split feed, a fact cache, a confirmed correction
    or the builder moved past them; the world matrix when it is missing or belongs to older facts. None when current."""
    import world
    return world.stale()


def stands():
    """WHETHER THE WORLD THIS CODE READS STANDS CURRENT, derived from the location itself by this code's own build rule (world.stale: the facts' builder,
    the store's sessions, the caches, the corrections, the index's list, the matrix reaching its records' last candle) - a read, never a builder's word
    that it was filled -> {stands, why, world, builder: the code that builds it (world.builder), read: what its build reads as it stands now (world.read_now)}. A read that fails is a world that does not stand, in its words."""
    import world
    builder = world.builder()
    try:
        s = dataset_stale()
        read = world.read_now()
        cubes = answering_cubes() if s is None else {}
    except Exception as e:
        return {"stands": False, "why": "the world could not be read: %s: %s" % (type(e).__name__, str(e)[:280]), "world": str(world.location()), "builder": builder, "read": None}
    if s is None and cubes is None:
        s = ("cubes", "the answering release did not say its locations (%s): the cubes its world holds are unknown" % paths.why_unknown())
    unlaid = [(z, c["unlaid"]) for z, c in (cubes or {}).items() if c["unlaid"] is not None]
    if s is None and unlaid:
        s = ("cubes", "; ".join("the universes' cube at %s: %s" % zc for zc in unlaid))
    return {"stands": s is None, "why": None if s is None else "%s: %s" % s, "world": str(world.location()), "builder": builder, "read": read,
            "cubes": {z: {k: v for k, v in c.items() if k != "unlaid"} for z, c in (cubes or {}).items()}}


def their_world():
    """WHETHER THIS PROCESS'S WORLD IS THE ONE ANSWERING, from the locations alone (never a grant: the supervisor's read of a candidate holds none)
    -> (False, None) where it is: no other release named beside this code (ORCHARD_ANSWERING_PORT), or the one named reads this same folder;
    (True, the answering world's folder) where it is not - a candidate's; (None, None) when the release named did not say its locations."""
    if not _os.environ.get("ORCHARD_ANSWERING_PORT"):
        return False, None
    import world
    theirs = paths.answering_location("world")
    if theirs is None:
        return None, None
    return (False, None) if Path(theirs).resolve() == Path(world.location()).resolve() else (True, Path(theirs))


def answering_cubes():
    """THE CUBES A CANDIDATE'S WORLD MUST HOLD, AS ITS READERS WILL READ THEM (2026-12-15: the first chart after a landing waited for a lay from
    nothing - its pass had laid no cube, nobody asks a candidate's world): where this world is not the one answering (their_world), every size
    the answering world holds a universes' cube at (world.held_cubes of its folder), each as world.cube_laid says it here -> {size: {unlaid,
    names, lacking}}; {} where this world answers (its readers' asks are its cubes); None when the release named did not say its locations."""
    import world
    other, theirs = their_world()
    if other is None:
        return None
    return {z: world.cube_laid(z) for z in world.held_cubes(theirs)} if other else {}


def fill():
    """THE WORLD THIS CODE READS MADE TO STAND BY ITS OWN PASS (a candidate's, before its gate: the supervisor's Versions.world_for): the one pass
    of the refresh, its stages run by what this process holds - the laid locations its code names that the release answering does not, and the
    kept root - so it writes its own world and kept derivations and reads everything shared; then its cubes' lays, until the world stands. Its
    starter's leash holds it: the supervisor gone, it ends. -> True when it stands; its last line is what the pass saw, as json - {stands; behind: a
    location it reads behind its writer (paths.Behind, or the answering release not saying its locations), in words; error: what it raised otherwise;
    why: its world's own why now; read: what it read as it began (world.read_now)} - facts, not a verdict: whether it waits or is held is its starter's
    one rule, on its own read after the pass (supervisor.fill_judged)."""
    threading.Thread(target=_leash, args=({"pass": True},), name="the supervisor's leash", daemon=True).start()
    was = stands()
    print("making the world this code reads (%s): %s" % (was["world"], "it stands" if was["stands"] else was["why"]), flush=True)
    if paths.new_locations() is None:
        print(_json.dumps({"stands": False, "behind": "the answering release did not say its locations (%s): nothing is known to be this pass's to write" % paths.why_unknown(),
                           "error": None, "why": was["why"], "read": was.get("read"), "world": was["world"]}), flush=True)
        return False
    _worker()
    for name in ("lays", "cubes"):                                 # THE CUBES ITS PASS LAYS, TO THEIR END: what the answering world holds is what its readers will read (stands)
        t = _w.get(name)
        if t is not None:
            t.join()
    now = stands()
    err = _w.get("error") or {}
    print(_json.dumps({"stands": now["stands"], "behind": ("the %s it reads is behind its writer: %s" % (err["behind"], err.get("msg"))) if err.get("behind") else None,
                       "error": None if err.get("behind") else err.get("msg"), "why": now["why"], "read": was.get("read"), "world": now["world"],
                       "cubes": now.get("cubes"), "books": _books_said()}), flush=True)
    return now["stands"]


def _books_said():
    """WHOSE WORK THE SAVED STRATEGIES' BOOKS ARE, derived from runs(): this pass's where it keeps them, else that of the pass keeping the world
    that answers, after that world's cubes - never a time (a book is made from its first candle again when the engine's code moved)."""
    if runs("the saved strategies' books"):
        return "this pass's, after its cubes"
    return "not this pass's: made for the readers of the world that answers, by that world's pass once it answers, after its cubes"


CANDLE_SET = "world"                # THE NAMES WHOSE 1-MINUTE CANDLES ARE KEPT: THE WHOLE MARKET (since 2026-10-12; the S&P 500 + macros set from 2026-10-08)


def candle_stretches():
    """[(the name Polygon knows a security by, from, to)] for EVERY security in the world, each by the names it carried (its label
    stretches, candles.label_stretches - the one reading of them), its whole life: the stretches whose 1-minute candles the archive keeps
    (the whole market). A living security's last stretch is open (`to` None: through the newest session whose data
    has ended) - ITS SESSIONS WITHOUT A TRADE ARE ASKED TOO (2026-11-10: ROKU and TCBI traded nothing on Monday 11-09, their stored labels
    ended at their last candle, Friday, so their Monday was never asked, never seen, and held the universes' hour candles at Friday)."""
    import candles
    import dataset_query as dq
    ds = dq._load()
    out = []
    for m in ds["recs"]:                                           # THE WHOLE MARKET: every security's whole life, under each ticker it carried
        for lab, a, b in candles.label_stretches(m["t"], None, None, ds):
            out.append((lab.replace("-", "."), a, b))
    return out


STAGES = {"S&P list": ("cache",),                                       # WHAT EACH STAGE OF THE PASS WRITES, by the locations paths names (paths.locations)
          "market's reply": ("archive", "store"),
          "events' sources": ("cache",),                                      # each ask of the IPO calendar, the dividends and the earnings calendar (events.keep)
          "sync": ("archive", "ingest", "cache", "store", "archive index"),
          "build": ("world",),                                               # the facts, the matrix; the identity ledger they read is kept current only where the cache is held (build_world)
          "store's files": ("store",),                                       # the store's files brought up after each pass's replies
          "world's derivations": ("world", "kept root"),                     # the memberships kept, the cubes laid
          "the saved strategies' books": ("kept root",),                      # each saved strategy's book kept, after the cubes
          "candles": ("archive",)}
SERVES = {"the saved strategies' books": "world"}   # A STAGE MADE FOR THE READERS OF A LOCATION (the first chart opened, the trader's round): it runs where that location is the one answering (paths.answering)
_UNHELD = set()


def runs(stage):
    """WHETHER THIS PROCESS RUNS A STAGE OF THE PASS: it holds every location the stage writes (paths.holds), and a stage made for the readers of a
    location (SERVES) runs where that location is the one the release answering reads. A stage it does not run is another's: the pass reads what
    that one made, and says so once."""
    serves = SERVES.get(stage)
    if paths.holds(*STAGES[stage]) and (serves is None or paths.answering(serves)):
        return True
    if stage not in _UNHELD:
        _UNHELD.add(stage)
        if not paths.holds(*STAGES[stage]):
            print("the %s: not this process's to write (it writes %s; this process holds %s) - read as its writer made it"
                  % (stage, ", ".join(STAGES[stage]), ", ".join(sorted(paths.grant())) or "none"), flush=True)
        else:
            print("the %s: made for the readers of the %s that answers, which this process's is not - the pass that keeps that one makes it" % (stage, serves), flush=True)
    return False


def _candles(p):
    """The 1-minute candles that must exist for CANDLE_SET, asked (ingest.sync_candles: a budget a pass, the rest next pass) - the pass `p`'s step."""
    import ingest
    p.at("sync", "syncing")
    rep = ingest.sync_candles("1minute", candle_stretches(), progress=lambda done, total, unit="sessions": p.said(done, total, unit))
    _w["candles"] = dict(rep, errors=rep["errors"][:3], when=_dt.datetime.now().isoformat(timespec="seconds"))
    if rep["errors"]:
        print(f"candle archive: {len(rep['errors'])} asks failed ({rep['errors'][0]})", flush=True)
    if rep["asked"]:
        print(f"candle archive: {rep['kept']} of {rep['asked']} asks kept, {rep['left']} left", flush=True)


def _worker():
    """sync -> (build if the store is complete and the dataset is stale) -> the world's derivations (_world_stands) - these also when the
    store is missing sessions but a world stands (2026-11-03) -> (the audit after a build) -> the 1-minute candles of CANDLE_SET. Every
    step and count moves the work under way (the one writer writes the status); any exception becomes the status' error and ends this pass."""
    import ingest
    import rounds
    if runs("market's reply"):
        _feed()
    failed = None
    with doing("the pass", "sync", "syncing") as p:                # THE PASS IS ONE PIECE OF THE WORK UNDER WAY: its handle is the refresh's, so "a pass is under way" is asked of it, never of its words
        _w.update({"pass": p, "started": _dt.datetime.now().isoformat(timespec="seconds")})
        write_data()                                               # the data's facts as the pass begins (its start is one of them; under a pass the build rule is not asked)
        try:
            def prog(done, total, unit="sessions"):
                p.said(done, total, unit)                         # sessions | facts | ...: the chip says which counts these are
            synced = runs("sync")
            rep = ingest.sync(progress=prog) if synced else {}
            if rep.get("busy"):
                return
            if synced:
                _w["sync"] = rep
            if rep.get("errors"):
                _w["error"] = {"where": "sync", "msg": "; ".join(rep["errors"][:3])[:300], "when": _dt.datetime.now().isoformat(timespec="seconds")}
            elif (_w["error"] or {}).get("where") == "sync":
                _w["error"] = None                                     # THIS pass's sync is the truth about sync: a clean one retires the last one's error (a build error waits for the next build)
            st = ingest.store_status()
            if (st["missing"] or not st["present"]) and not paths.holds("archive"):
                raise paths.Behind("archive", "the archive lacks %d of the %d sessions its calendar names (first: %s): its writer asks them"
                                   % (len(st["missing"]) or st["expected"], st["expected"], (st["missing"] or ["all"])[0]))
            if st["missing"] or not st["present"]:
                if dataset_through() is not None and runs("world's derivations"):
                    _world_stands()                                # THE WORLD THAT STANDS GETS ITS DERIVATIONS (2026-11-03): the next version waits for its pack; this one's books and cubes do not
                return                                             # not buildable yet: the status says how far along the store is
            if not dataset_stale():
                if not rep.get("errors"):
                    _w["error"] = None
                    _w["last_ok"] = _dt.datetime.now().isoformat(timespec="seconds")
                if runs("world's derivations"):
                    _world_stands()
                if runs("candles"):
                    _candles(p)                                     # the dataset is current: the universe's candles, a budget a pass
                return
            if not runs("build"):
                return
            p.at("build", "building")
            t0 = _time.time()
            import world
            r = world.build(progress=lambda done, total: prog(done, total, "securities identified"), holds=paths.holds)   # what this process does not hold is read as its writer keeps it
            _w["build"] = dict(r, when=_dt.datetime.now().isoformat(timespec="seconds"), secs=round(_time.time() - t0))
            print(f"the world rebuilt in {_time.time() - t0:.0f}s ({r})", flush=True)
            check_newest()
            if runs("world's derivations"):
                _world_stands()
            _w["error"] = None if not rep.get("errors") else _w["error"]
            _w["last_ok"] = _dt.datetime.now().isoformat(timespec="seconds")
            p.at("audit", "building")
            try:                                                   # the data audit after EVERY rebuild — the selftest of data
                import audit_data
                fails, warns, _ = audit_data.run()
                print(f"data audit: {fails} FAIL, {warns} WARN", flush=True)
            except Exception as e:
                print(f"data audit skipped ({str(e)[:120]})", flush=True)
            if runs("candles"):
                _candles(p)                                         # the dataset is current again: the universe's candles, a budget a pass
        except Exception as e:
            person = getattr(e, "waits_on_person", False) is True          # A FAILURE THAT WAITS ON A PERSON (a setting Missing or Bad: settings.py), as the error was born: in its own words, which were written for that person (what the page says of it is the making's own need, waits_on_person)
            _w["error"] = {"where": p.step or "refresh", "msg": str(e)[:280] if person else f"{type(e).__name__}: {str(e)[:280]}", "when": _dt.datetime.now().isoformat(timespec="seconds"),
                           "behind": getattr(e, "location", None) if isinstance(e, paths.Behind) else None}   # behind: a location read and behind its writer: what the pass waits on
            failed = "%s: %s: %s" % (p.step or "refresh", type(e).__name__, str(e)[:280])
            print(f"refresh {p.step} FAILED: {e}", flush=True)
        finally:
            _w.update({"pass": None, "ended": _dt.datetime.now().isoformat(timespec="seconds")})
            write_data()                                           # THE DATA'S FACTS AS THE PASS ENDS, the build rule asked - written before the pass leaves the list, so the composed status never reads a data file older than the pass's end without the pass beside it
            rounds.said("refresh", failed)                             # A LOOP'S ROUND IS SAID: a pass that raised is the supervisor's alert 'refresh failing' at once, until a pass ends without raising


FEED_LOOK = 5.0                                       # seconds between looks at whether the market's reply is older than the feed's candle length


def _feed(stop=None):
    """THE MARKET'S REPLY KEPT CURRENT (2026-11-04): one thread of the refresh's process and the one asker on the machine; every other process maps the file it lays (ingest.live_feed, candle_store.put_reply). A pass may take minutes and the feed
    does not wait for it. A feed error - the feed's failed ask, its answer (ingest.live_market's Unread: kept beside the reply for every reader), or a
    step that raised - lands in the status once, and the step after the failure's candle length asks again."""
    with _w["lock"]:
        t = _w.get("feed")
        if t is not None and t.is_alive():
            return

        def run():
            import candle_store as cs
            import ingest
            import rounds
            said = None
            while stop is None or not stop():
                try:
                    got = ingest.live_feed(piece=doing)            # a piece of the work only while the vendor is asked (ingest.live_market)
                    failed = "; ".join("%s: %s" % (sz, a["words"]) for sz, a in got.items() if isinstance(a, cs.Unread))
                except Exception as e:
                    failed = "%s: %s" % (type(e).__name__, e)
                rounds.said("refresh feed", failed[:300] if failed else None)   # A LOOP'S ROUND IS SAID: a step that failed is the alert 'refresh feed failing' at once, until a step passes
                if failed and said != failed[:80]:
                    note_said("the market's reply", failed)
                said = failed[:80] if failed else None
                _time.sleep(FEED_LOOK)
        t = threading.Thread(target=run, name="the market's reply", daemon=True)
        _w["feed"] = t
        t.start()


EVENTS_ROUND = "refresh events"                       # the events' asker's name among the loops whose rounds are said (rounds): the alert when its look fails, and what the Events pane says then


def _events_feed(every=FEED_LOOK, stop=None):
    """THE EVENTS FEED KEPT CURRENT (2026-12-24): the machine's one asker of the events' sources - the IPO calendar, the watched names' dividends, the
    earnings calendar - whoever looks at them. Each look asks what is due (events.ask_due: how often is that rule's, never the look's; a
    look that finds nothing due reads the machine's own files) and keeps it, in a thread of its own: a pass of minutes holds it not, and it holds no pass. It runs where the process keeps what the outside sources say (runs), so a
    proving instance, a candidate's fill and a session's process start none. While the machine waits on a person for a setting nothing is
    asked: a refusal would stand for the vendor's word under that label. A look that raised is said (rounds: the alert) and looked again; a source's refusal is
    no failure of the look - it is kept, and the pane says it."""
    if not runs("events' sources"):
        return None
    import events                                          # before the thread is: a module is loaded here once, never by two threads together
    import ingest  # noqa: F401                            # waits_on_person asks it
    import rounds

    def run():
        srcs, owed = events.sources(), []
        while stop is None or not stop():
            failed = None
            try:
                if waits_on_person() is None:
                    events.ask_due(srcs, owed, piece=doing, log=lambda line: print(_dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S ") + line, flush=True))
            except Exception as e:
                failed = "%s: %s" % (type(e).__name__, str(e)[:300])
                print("the events feed's look FAILED: %s" % failed, flush=True)
            try:
                rounds.said(EVENTS_ROUND, failed)
            except OSError as e:                           # a disk that takes no write takes no word either: the asker goes on
                print("the events feed's round could not be said: %s" % e, flush=True)
            _time.sleep(every)
    t = threading.Thread(target=run, name="the events feed", daemon=True)
    t.start()
    return t


def _books(log):
    """THE SAVED STRATEGIES' BOOKS ARE MADE WITH THE WORLD (2026-11-03: a universe strategy's book took minutes at its first ask
    after every world rebuild - the first chart opened waited for it). Every saved strategy over a universe whose words name their own
    candles (rule_strategy.own_res) is made here once the world stands, in the refresh's own process (measured: this pass stood at 150
    of 672 in the engine's child, beside the pane's runs and through a gate): kept on disk, the first chart finds it. A strategy whose words
    read the chart's candles has a book per chart: the chart's to ask. A failure is logged, never fatal."""
    import rule_strategy as RS
    import rules as RL
    import saved_strategies as _ss
    import strategy as _eng
    for name, recipe in _ss.every().items():
        u, spec = recipe.get("universe"), recipe["spec"]          # a saved strategy carries its spec (saved_strategies)
        if not isinstance(u, dict) or "list" in u:
            continue
        t0 = _time.time()
        try:
            rule = RL.decode(spec)
            own = RS.own_res(rule)
            if own is None:
                log("the book of %r: its words read the chart's candles - the chart's to ask" % name)
                continue
            d = _eng.book_fills(spec, own)
            log("the book of %r stands: %d instruments, %d trades, %.0f s" % (name, len(d.get("instruments") or []), sum(len(v) for v in (d.get("fills") or {}).values()), _time.time() - t0))
        except Exception as ex:
            log("the book of %r: %s: %s" % (name, type(ex).__name__, str(ex)[:160]))


def _booked(log):
    """The books, as a piece of the work under way (no count of their own yet: said with the moment they began)."""
    with doing("the saved strategies' books"):
        _books(log)


def _fetch_wants():
    """What the serving program's reads asked for, {cubes, files}, as it answers it. The supervisor names the live server's port to its own refresh; a refresh run by hand has none and asks nothing."""
    port = _os.environ.get("ORCHARD_SERVER_PORT")
    if not port:
        return {"cubes": {}, "files": []}
    import urllib.request
    with urllib.request.urlopen(urllib.request.Request("http://127.0.0.1:%s/wants" % port, headers={"X-Orchard-Machine": "1"}), timeout=10) as r:   # the machine's ask, never one of the user's
        return _json.loads(r.read())


def _asked_cubes(log):
    """THE REFRESH'S OWN QUEUE OF WHAT WAS ASKED FOR (2026-11-04, world.want, candle_store.want_file): taken from the live server inside the program, each cube logged with the moment, the process and the job that asked. The server restarting answers nothing this pass; its wants are born again at the next ask. -> (cubes, files)."""
    q, qf = _w.setdefault("wants", {}), _w.setdefault("file_wants", set())
    try:
        got = _fetch_wants()
    except OSError as ex:
        log("the cubes asked for: the server did not answer: %s" % str(ex)[:120])
        return q, qf
    for z, who in got["cubes"].items():
        if z not in q:
            q[z] = who
            log("the universes' cube at %s: asked for, %s" % (z, who))
    other, theirs = their_world()                                  # A CANDIDATE'S WORLD IS ASKED WHAT THE ANSWERING ONE HOLDS (answering_cubes)
    if other:
        import world
        for z in world.held_cubes(theirs):
            if z not in q:
                q[z] = {"held by the answering world": str(theirs)}
                log("the universes' cube at %s: held by the answering world (%s)" % (z, theirs))
    qf.update(tuple(x) for x in got["files"])
    return q, qf


def _world_stands():
    """A WORLD THAT STANDS GETS ITS DERIVATIONS FIRST (2026-11-05: the archive's budget ran about nine minutes ahead of the cubes and a landing ended the pass inside it, so from 01:01 to 01:50 no cube moved, new facts landing at 01:30; the first reader made the memberships, 27 s on the menu): the memberships, made here and never by a reader, then the cubes' threads. The archive's budget and the audit wait for neither."""
    import world
    world.keep_members(log=lambda line: print(line, flush=True))
    _cubes()


def _cubes():
    """THE UNIVERSES' CUBES KEPT CURRENT (2026-11-03): world.bring_up_cubes once the world stands - in its own thread, so a long first lay
    never holds the next pass's sync; one at a time (a pass finding one under way leaves it be). THE CUBES FIRST, THE BOOKS AFTER (2026-11-04: the books had grown to hours beside a landing an hour, and restarted with
    it, so the cubes they ran ahead of were never reached and every chart read a cube hours old; a book reads faster off a current cube, and a lay continues after a restart)."""
    with _w["lock"]:
        import candle_store as cs
        import world
        log = lambda line: print(line, flush=True)
        asked, asked_files = _asked_cubes(log)
        f = _w.get("files")
        if runs("store's files") and (f is None or not f.is_alive()):   # A READER NEVER WRITES A NAME'S FILE (2026-11-04): after every pass's replies, never held by the books

            def files():
                with doing("the store's files"):
                    rep = cs.bring_up(log, asked=sorted(asked_files))
                if rep["failed"]:
                    note_error("store files", RuntimeError("%d files not brought up (the refresh's log names them)" % rep["failed"]))
            f = threading.Thread(target=files, name="store-files", daemon=True)
            _w["files"] = f
            f.start()
        lays = _w.get("lays")
        if lays is None or not lays.is_alive():            # A LAY NEVER HOLDS A CONTINUATION (2026-11-04): beside the loop, not in it
            lays = threading.Thread(target=lambda: world.lay_cubes(dict(asked), log=log, piece=doing), name="world-lays", daemon=True)
            _w["lays"] = lays
            lays.start()
        t = _w.get("cubes")
        if t is not None and t.is_alive():
            return

        def run():
            if f is not None:
                f.join()                                   # the files first, the cubes laid from them, the books reading those
            world.bring_up_cubes(dict(asked), log=log, piece=doing)
            books = _w.get("books")
            if runs("the saved strategies' books") and (books is None or not books.is_alive()):     # A BOOK NEVER HOLDS A CUBE (2026-11-05: from 03:01 to 03:33 no cube moved, the books running on new facts in this thread): reading what was just kept, beside the next pass
                books = threading.Thread(target=lambda: _booked(log), name="world-books", daemon=True)
                _w["books"] = books
                books.start()
        t = threading.Thread(target=run, name="world-cubes", daemon=True)
        _w["cubes"] = t
        t.start()


def main():
    """A PAGE LOAD ASKS FOR A PASS (the server's page route and its start): the moment of a file the refresh's process reads. Never blocks, never
    raises. The status file stands before any page asks (served)."""
    try:
        if not state_file("status").exists():
            write_data()
        fileio.write_text(state_file("asked"), str(_time.time()))
    except Exception as e:
        note_error("asking the refresh for a pass", e)


def failing(path=None):
    """THE ALERT'S SENTENCE (2026-11-10: 28 builds of the world failed over two hours - 'refresh build FAILED: life' - and nothing said so): the
    error of the world's last build while it stands, None while the world builds or has not failed. A build's error stands until a build ends
    well (a clean sync retires only a sync's). ABSENT AND UNREADABLE ARE TWO FACTS: no status yet says nothing; one that cannot be read says so."""
    try:
        d = fileio.read_json(state_file("status") if path is None else path)
    except FileNotFoundError:
        return None
    except Exception as ex:
        return "the refresh's status could not be read: %s: %s" % (type(ex).__name__, str(ex)[:300])
    e = d.get("error") or {}
    if e.get("where") == "build":
        return "the world's build failed at %s: %s" % (e.get("when"), e.get("msg"))
    return None


def check_newest(path=None):
    """THE NEWEST CANDLES AGAINST THE VENDOR'S, after every build of the world (world.newest_differs: an adjustment found on a living
    security's newest candle of the sessions its facts were built from is one applied where none can apply). Writes what differed, or why the check could not be made - a check
    that cannot run is no check, and says so - with the world it read, for the supervisor's alert (newest_wrong)."""
    import dataset_query as dq
    import world
    t0 = _time.time()
    try:
        ds = dq._load()
        out = {"facts_built": ds["matrix"]["facts_built"], "matrix": ds["matrix"]["file"], "differs": world.newest_differs(ds)}
    except Exception as e:
        out = {"error": f"{type(e).__name__}: {str(e)[:280]}"}
    out.update(at=_dt.datetime.now().isoformat(timespec="seconds"), secs=round(_time.time() - t0, 1))
    fileio.write_json(state_file("newest") if path is None else path, out)
    print("the newest candles against the vendor's: " + (f"could not be checked: {out['error']}" if "error" in out else f"{len(out['differs'])} differ") + f" ({out['secs']} s)", flush=True)
    return out


def newest_wrong(path=None):
    """THE ALERT'S SENTENCE while the last check found a living security whose newest candle as served is not the vendor's - each named
    with the factor between the two, the furthest first - or could not be made; None while every newest candle was the vendor's, or before
    a first check. ABSENT AND UNREADABLE ARE TWO FACTS: no check yet says nothing; one that cannot be read says so."""
    try:
        d = fileio.read_json(state_file("newest") if path is None else path)
    except FileNotFoundError:
        return None
    except Exception as ex:
        return "the check of the newest candles against the vendor's could not be read: %s: %s" % (type(ex).__name__, str(ex)[:300])
    if d.get("error"):
        return "the check of the newest candles against the vendor's could not be made at %s: %s" % (d.get("at"), d["error"])
    diff = d.get("differs") or []
    if not diff:
        return None

    def one(x):
        if x["vendor"] is None:
            return "%s (%s): the vendor holds no such candle" % (x["t"], x["ticker"])
        if x["served"] is None:
            return "%s (%s): no close served, the vendor's $%.6g" % (x["t"], x["ticker"], x["vendor"])
        return "%s (%s) x%.6g: $%.6g served, the vendor's $%.6g" % (x["t"], x["ticker"], x["factor"], x["served"], x["vendor"])
    named = diff[:10]
    return ("%d living securit%s serve a newest candle that is not the vendor's (checked %s): " % (len(diff), "y" if len(diff) == 1 else "ies", d.get("at"))
            + "; ".join(one(x) for x in named) + ("; and %d more in %s" % (len(diff) - len(named), state_file("newest").name) if len(diff) > len(named) else ""))


def served():
    """What /datastatus answers where the refresh runs: the status composed (composed) of the data's facts its process last derived and the
    work under way it last wrote - no work file yet is no work."""
    try:
        work = fileio.read_json(state_file("work"))
    except FileNotFoundError:
        work = []
    return composed(fileio.read_json(state_file("status")), work)


def _asked_at():
    try:
        return fileio.stat(state_file("asked")).st_mtime_ns
    except OSError:
        return None


def _passes(state, clock=_time.time, pause=1.0, stop=None):
    """One pass at a time: at the start, every RETRY_S, and when a page load asked; an ask while a pass runs is that pass."""
    seen, last = _asked_at(), None
    while stop is None or not stop():
        now, asked = clock(), _asked_at()
        if last is None or now - last >= RETRY_S or asked != seen:
            seen, last = asked, now
            state["pass"] = True
            try:
                try:
                    import index_list
                    if runs("S&P list"):
                        index_list.refresh()               # THE S&P LIST'S PUBLIC TABLES (2026-11-04): asks the revision ids, fetches a page that moved, kept as sent; a reply that does not parse leaves the last good one. BEFORE anything derives a status from them (on a cold machine the first status threw: every later line of the pass said so)
                except Exception as e:
                    note_error("the S&P list", e)
                _worker()
            finally:
                state["pass"] = False
            seen = _asked_at()
        _time.sleep(pause)


def _leash(state, every=1.0, head_every=10.0):
    """The supervisor gone: this process ends, nothing lingers. The code changed: it exits RELOAD_EXIT for the supervisor to start it again, between
    passes - a pass under way ends first (the books and the cubes, their own thread, are kept on disk as they go and begin again)."""
    import procs
    sup = procs.starter(_os.environ.get("ORCHARD_SUP_PID"))   # the supervisor that started this process, read once at its start
    born, checked = procs.head(ROOT), _time.time()
    while True:
        _time.sleep(every)
        if sup is not None and not procs.running(sup):
            print("supervisor gone - the refresh's process ends.", flush=True)
            _os._exit(0)
        if not state["pass"] and _time.time() - checked >= head_every:
            checked = _time.time()
            now = procs.head(ROOT)
            if now != born:
                print("code changed (%s -> %s) - exiting for the supervisor to start me again" % (str(born)[:7], str(now)[:7]), flush=True)
                _os._exit(RELOAD_EXIT)


def _process():
    """THE REFRESH IS ITS OWN PROCESS, THE SUPERVISOR'S CHILD (2026-11-04, the machine's map: Python held the serving worker's interpreter lock at
    764 of 1500 sampled instants, nearly all of them this pass's loops, 18 serving asks; after, 36 and none of them this): a crash is the
    supervisor's record and storm handling (crashes_refresh.json), its lines in logs/refresh.log, below normal as the supervisor names the machine's own work (env.stand_as), so no page waits for it.
    A gate never holds it (2026-10-31): the gate's suite reads the frozen world, nothing the data work writes while it runs."""
    state = {"pass": False}
    threading.Thread(target=_leash, args=(state,), name="the supervisor's leash", daemon=True).start()
    _events_feed()
    _passes(state)


def note_error(where, e):
    """A failure seen by a caller (serve.py's page-load / refresher paths) lands in the status, not a log line."""
    note_said(where, f"{type(e).__name__}: {e}")


def note_said(where, words):
    """A failure in its own words (the exception's class and message, or a failed answer's words) landed in the status."""
    _w["error"] = {"where": where, "msg": words[:300], "when": _dt.datetime.now().isoformat(timespec="seconds")}
    write_data()


SCHEDULE_BACK, SCHEDULE_AHEAD = 60, 10                # the sessions the page is given: the last 60 closed (how far behind it can say exactly) and the next 10


def _read_failed(where, e, now):
    """A read that failed while a status was derived: said in that status, never kept as the work's last error."""
    return {"where": where, "msg": f"{type(e).__name__}: {str(e)[:200]}", "when": now.isoformat(timespec="seconds")}


WORK_KEYS = ("work", "first_time", "retry_s", "last_ok", "started", "facts", "edgar", "audit")   # the facts of the data work: said only by the process that does it


def waits_on_person():
    """WHETHER THE WORLD'S MAKING WAITS ON A PERSON, ASKED NOW: what it needs a person to have given (ingest.needs: the settings its pass
    reads, as this process reads them) -> None when all is given; else the one sentence that person is told (settings.told: each setting
    not given by its title and its name, the file and the example line) - names and the table's words, never a value. A world's absence
    with nothing here is a making under way, and says so in its own words."""
    import ingest
    try:
        ingest.needs()
    except (settings.Missing, settings.Bad) as e:
        return settings.told(e)
    return None


def reach(now=None, store=None, world_through=_UNSET):
    """WHERE THE INSTANCE'S DATA REACHES BY ITS NOW - the status every instance serves of itself (exchange_time.now: the moment it was
    checked is that now, on the machine's own clock face; the sessions expected and held are those closed by it): the world's last ended
    candle (world_through), what the panes show (ingest.shows: the newest session the world, the store or the feed's reply holds, the edge -
    exchange_time.latest_traded, /edge's own - bounding it) and its words, how far each holder reaches, the store's held sessions and tail,
    the exchange's schedule, and a state of those facts alone - "behind" only when there is no dataset. What must be rebuilt (the build
    rule's verdict, world.stale) is a fact of the data work: only a process with a pass can act on it, so status() says it, never reach. It holds no fact of the data work (WORK_KEYS): an instance
    that does none - a verify instance, a proving instance, a research bench - has no work to report, no failure of it and no retry; the
    work's facts are added by status(), in the process that does it. A read that fails is this derivation's failure, said here (error) and
    gone at the next derivation that reads. `store`/`world_through` are injectable for the rig; production reads them."""
    import ingest
    now = now or XT.now().astimezone().replace(tzinfo=None)
    said = None
    try:
        st = store if store is not None else ingest.store_status()
    except Exception as e:                                     # even the store's own read failing is a status
        st = {"expected": 0, "present": 0, "missing": [], "tail": [], "through": None, "target": str(ingest.latest_expected_session())}
        said = _read_failed("store", e, now)
    world_through = dataset_through() if world_through is _UNSET else world_through
    target = st["target"]
    missing = len(st["missing"]) if isinstance(st["missing"], list) else int(st["missing"])
    holes = list(st["missing"])[:3] if isinstance(st["missing"], list) else []      # NAME the sessions the store lacks (a hole blocks every build until it lands)
    cal = XT.Calendar.xnys()
    now_ns = XT.now_ns()
    k_now = cal.last_closed(now_ns)
    sh = ingest.shows(world_through, st, XT.latest_traded_label(cal, now_ns))   # the trading day the market last traded in (the calendar's)
    d = {"world_through": world_through, "target": target, "checked": now.isoformat(timespec="seconds"),
         "shows": None if sh is None else {k: v for k, v in sh.items() if k != "entry"}, "shows_said": ingest.shows_said(sh, st["tail"]),
         "reaches_said": ingest.reaches_said(world_through, st),
         "schedule": cal.schedule(k_now - SCHEDULE_BACK + 1, k_now + SCHEDULE_AHEAD + 1),   # THE PAGE'S SESSIONS (2026-10-02): the exchange's own, early closes and holidays - the browser keeps no calendar
         "store": {"expected": st["expected"], "present": st["present"], "missing": missing, "missing_first": holes,
                   "through": st["through"], "tail": st["tail"][:3], "tail_n": len(st["tail"]), "tail_said": ingest.tail_said(st["tail"]),
                   "splits_read": int(st.get("splits_read") or 0)},   # THE SESSIONS AFTER THE LAST HELD, each with its state and moment (ingest.store_status), and their words in the one table (ingest.tail_said)
         "error": said}
    if said:
        d["state"] = "failed"
        d["note"] = f"{said['where']} failed: {said['msg']}"
    elif world_through is None:
        d["state"] = "behind"
        d["note"] = "no dataset yet" + (f" — the store holds {st['present']} of {st['expected']} sessions" if st["expected"] else " — the store is empty")
    elif missing:
        d["state"] = "missing"                                 # A HOLE IS A FAULT: it blocks every build until it lands (red where it is shown)
        d["note"] = f"the store is missing {missing} session(s) ({', '.join(holes)}{'…' if missing > len(holes) else ''}); the dataset cannot rebuild until they land"
    elif st["tail"]:
        d["state"] = "waiting"                                 # the sessions after the last held (ingest.store_status's tail): what follows every close, never a fault
        d["note"] = d["store"]["tail_said"]
    else:
        d["state"] = "current"
        d["note"] = ""
    return d


def _overdue(due, passing, started, ended, now):
    """WHETHER THE REFRESH COULD HAVE ASKED A SESSION AND DID NOT, derived from what it did (its pass's start and end, the session's due moment - every
    one the machine's own clock face, naive local): never while a pass is under way, however long it runs (its activity says what it does); after
    one, when that pass began after the session was due (its sync asked and the session is still not asked), or when no pass has begun for the
    refresh's cadence since the last one ended and since the session was due."""
    if passing or ended is None:
        return False
    if started is not None and started >= due:
        return True
    return (now - max(_dt.datetime.fromisoformat(ended), _dt.datetime.fromisoformat(due))).total_seconds() > RETRY_S


def status(now=None, store=None, world_through=_UNSET, facts=None, edgar=None, stale=_UNSET):
    """THE STATUS AS A READER GETS IT, NOW, IN THIS PROCESS: the data's facts derived (data_status) composed with the work under way."""
    return composed(data_status(now, store, world_through, facts, edgar, stale), work_under_way())


def composed(data, work):
    """THE STATUS A READER GETS, ONE FUNCTION FOR EVERY READER (served, for /datastatus; status, in this process): the data's facts (data_status)
    and the work under way (work_under_way), and the one word that is a function of both - the state: the word the first piece that puts the
    data work in a state says while it runs (the pass: syncing, building); else the data's own word. Neither file holds a word that is a
    function of the other. A PIECE'S COUNT IS SAID ONCE, IN ITS ENTRY: the note stays the data's own (data_status), never a second saying of it."""
    d = dict(data, work=work)
    pw = next((e for e in work if e.get("state")), None)
    if pw is None:
        return d
    d["state"] = pw["state"]
    if pw["state"] == "syncing":
        unit = (pw.get("count") or {}).get("unit") or "sessions"
        d["first_time"] = data.get("world_through") is None or (unit == "facts" and not (data.get("facts") or {}).get("present"))   # THE MACHINE'S FIRST SETUP, said once here: the chip reads it, never a unit's word
    return d


def data_status(now=None, store=None, world_through=_UNSET, facts=None, edgar=None, stale=_UNSET):
    """THE DATA'S FACTS WHERE THE DATA WORK RUNS (the refresh's process writes them, write_data): the instance's reach and, over it, what the
    work leaves - the build rule's verdict (asked only when no pass is under way: the pass acts on it, its step is then the state), its last
    error and its cadence, the reference and EDGAR records it still has to fetch, the audit's verdict - never a word of the work under way
    (composed adds it). A read that fails here is said in this status and never kept as the work's last error. `store`/`world_through`/
    `facts`/`edgar`/`stale` are injectable for the rig; production reads them."""
    import ingest
    now = now or XT.now().astimezone().replace(tzinfo=None)
    pw = _w["pass"]                                            # the pass under way, by its handle (None: none)
    d = reach(now, store, world_through)
    if pw is None and d["state"] in ("current", "waiting") and d["world_through"] is not None:   # WHAT MUST BE REBUILT, said where the work runs and only when no pass is under way (its step is then the state) - whatever else is under way: the build rule reads the facts and the world matrix, which no other piece writes; derived at each status, never kept
        try:
            verdict = dataset_stale() if stale is _UNSET else stale
        except Exception as e:                                 # the build rule's read failing is a status too
            verdict, d["error"] = None, _read_failed("world", e, now)
            d["state"], d["note"] = "failed", "world failed: " + d["error"]["msg"]
        if verdict is not None:
            d["state"] = "behind"                              # the build rule's verdict and the work's promise, together
            d["note"] = f"the world is stale by its build rule ({verdict[0]}: {verdict[1]}) - the dataset rebuilds next pass"
    said = None
    try:
        fx = facts if facts is not None else ingest.facts_status()
    except Exception as e:                                     # the facts store's read failing is a status too
        fx = {"expected": 0, "present": 0, "missing": 0, "missing_first": []}
        said = _read_failed("facts", e, now)
    fmissing = int(fx.get("missing") or 0)
    try:
        ed = edgar if edgar is not None else ingest.edgar_status()
    except Exception as e:
        ed = {"expected": 0, "earn_present": 0, "earn_missing": 0, "quarters_present": 0, "quarters_missing": 0}
        said = said or _read_failed("edgar", e, now)
    emissing = int(ed.get("earn_missing") or 0) + int(ed.get("quarters_missing") or 0)
    err = _w["error"] or d["error"] or said
    through, st = d["world_through"], d["store"]
    late = [e for e in st["tail"] if e["state"] == ingest.NOT_ASKED and _overdue(e["at"], pw is not None, _w["started"], _w["ended"], now)]
    if late and not err:                                       # AN ASK OVERDUE IS THE REFRESH'S FAULT, said where its faults are said (never kept as the work's last error: derived again at every status)
        err = {"where": "sync", "msg": "the ask of %s is overdue: due since %s, and the refresh did not ask it (%s)" % (late[0]["session"], late[0]["at"].replace("T", " "),
               "its last pass began after it was due" if _w["started"] and _w["started"] >= late[0]["at"] else "no pass for %d min" % ((now - _dt.datetime.fromisoformat(_w["ended"])).total_seconds() // 60)),
               "when": now.isoformat(timespec="seconds")}
    d.update({"facts": {"expected": fx.get("expected", 0), "present": fx.get("present", 0), "missing": fmissing, "missing_first": list(fx.get("missing_first") or [])[:3]},
              "edgar": {"expected": ed.get("expected", 0), "earn_missing": int(ed.get("earn_missing") or 0), "quarters_missing": int(ed.get("quarters_missing") or 0)},
              "error": err, "retry_s": RETRY_S, "last_ok": _w["last_ok"], "started": _w["started"]})
    if err:
        d["state"] = "failed"
        d["note"] = f"{err['where']} failed: {err['msg']} — retries every {RETRY_S // 60} min"
    elif d["state"] == "current" and fmissing:
        d["state"] = "waiting"                                     # prices complete, facts not: NOT current — the map's sizes/types/names for those names are unknown
        d["note"] = f"reference facts missing for {fmissing} of {fx.get('expected', 0)} names ({', '.join(fx.get('missing_first') or [])}{'…' if fmissing > 3 else ''}); fetched next pass"
    elif d["state"] == "current" and emissing:
        d["state"] = "waiting"                                     # prices + reference complete, the EDGAR stores not: NOT current — EPS bars / P/E for those names are unknown
        d["note"] = f"EDGAR facts missing: {ed.get('earn_missing', 0)} earnings-date and {ed.get('quarters_missing', 0)} quarterly-filing records of {ed.get('expected', 0)} names; fetched next pass"
    try:
        import audit_data
        a = fileio.read_json(audit_data.out())
        d["audit"] = {"fails": a.get("fails"), "warns": a.get("warns")}
    except (OSError, ValueError):
        d["audit"] = None
    return d


_status_lock = threading.Lock()                # the pass, a caller's error and a page load's first status each write: one at a time


def write_data():
    """Write the data's facts (data_status) atomically, at the moments they are derived: a pass's start and end, a caller's error, a page load's
    first status - never on a move of the work. DERIVED AND WRITTEN UNDER ONE LOCK, so facts derived earlier are never written over ones derived
    later; the file is replaced whole (fileio.write_bytes), so a reader opens it before or after a write, never half written. A write failure is
    printed, never raised."""
    try:
        with _status_lock:
            fileio.write_text(state_file("status"), _json.dumps(data_status()))
    except Exception as e:
        print(f"status write failed: {e}", flush=True)


def _on_a_hand_machine():
    """THE RIG RUNS ON A MACHINE OF ITS OWN (2026-12-24: the rig's passes stand as the refresh's duty does, holding the grant - on whatever data root
    its starter named. A thread of its feed outlived its hand ask, asked in earnest without a key, and laid that failure in the machine's store,
    where the live refresh read it and said it as its own alert): its process is given a fresh data root, state, computer's home and saved
    work, whatever its starter's environment names, so nothing it does, or leaves running, can reach the machine's. -> its exit code."""
    import scratch
    home = Path(scratch.folder(prefix="orchard-refresh-machine-"))
    e = {k: v for k, v in settings.without(_os.environ).items() if not k.startswith("ORCHARD_") or k == "ORCHARD_PRIORITY"}
    e.update({"ORCHARD_" + k: str(home / k.lower()) for k in ("LOCAL", "STATE", "COMPUTER", "DATA")})
    for d in ("local", "state", "computer", "data"):
        (home / d).mkdir()
    return subprocess.run([sys.executable, str(HERE / "refresh.py"), "--selftest", "--here"], cwd=str(HERE), env=e).returncode


def _selftest():
    """Status derivation rig: each state renders the right JSON from injected real-shaped state; a raised
    failure lands as failed with its message; a store read failure is itself a status."""
    import scratch
    if not (paths.LOCAL.is_relative_to(scratch.HOME) and paths.STATE.is_relative_to(scratch.HOME)):
        raise RuntimeError("the refresh's rig stands on a machine of its own, never on %s: python app/refresh.py --selftest" % paths.LOCAL)
    settings.ROOT = Path(scratch.folder(prefix="orchard-refresh-settings-"))   # no setting of the checkout's file: no key an ask of the vendor could carry
    started_on = paths.STATE

    def held_whole(folder):
        """Every file under a folder: (its path inside it, its size, its moment written)."""
        out = []
        for root, _dirs, names in _os.walk(folder):
            for n in names:
                f = Path(root) / n
                try:
                    st_ = f.stat()
                except OSError:
                    continue
                out.append((f.relative_to(folder).as_posix(), st_.st_size, st_.st_mtime_ns))
        return sorted(out)
    left = held_whole(started_on)                                   # the state the rig was started on, every file of it

    def list_held():
        return sorted((p.name, p.stat().st_size, p.stat().st_mtime_ns) for p in paths.INDEX_LIST.glob("*")) if paths.INDEX_LIST.exists() else []
    list_was = list_held()                                          # the machine's S&P list as the rig found it
    paths.STATE = Path(scratch.folder(prefix="orchard-refresh-rig-"))   # A RIG SAYS ITS ROUNDS UNDER A STATE OF ITS OWN, from its first line to its exit: never restored - this process ends with the rig, and the feed thread the rig starts never ends (it says its rounds here until the process exits)
    fails = []
    paths._GRANT = frozenset({paths.WORLD_SAID, paths.KEPT_WORD})   # the passes below stand as the refresh's duty does, holding what it writes, on the rig's own state
    now = _dt.datetime(2026, 8, 18, 18, 0, 0)
    base = {"expected": 2167, "present": 2167, "missing": [], "tail": [], "through": "2026-08-17", "target": "2026-08-17"}
    saved = dict(_w)
    FX = {"expected": 24000, "present": 24000, "missing": 0, "missing_first": []}   # facts complete unless a case says otherwise
    ED = {"expected": 692, "earn_present": 692, "earn_missing": 0, "quarters_present": 692, "quarters_missing": 0}   # EDGAR stores complete unless a case says otherwise
    moved_was = _moved
    globals()["_moved"] = lambda at_once: None                      # the status cases derive it by hand: the writer is a case of its own (THE ONE WRITER)

    def passing(step, done=None, total=None, unit="sessions"):
        """The pass under way at `step` with its count, as the worker's handle stands it (None: no pass)."""
        with _pieces["lock"]:
            if _w["pass"] in _pieces["list"]:
                _pieces["list"].remove(_w["pass"])
            q = None
            if step is not None:
                _pieces["n"] += 1
                q = Piece("the pass", _pieces["n"])
                q.step, q.state = step, {"sync": "syncing", "build": "building", "audit": "building"}[step]   # as the worker steps it
                q.count = None if done is None else {"done": done, "total": total, "unit": unit, "since_ns": _time.time_ns()}
                _pieces["list"].append(q)
        _w["pass"] = q

    def counts(s):
        """The work a status says: (step, done, total, unit) of each piece, in its order."""
        return [(e["step"],) + tuple((e["count"] or {}).get(k) for k in ("done", "total", "unit")) for e in s["work"]]

    def own(s, **at):
        """A PIECE'S COUNT IS SAID ONCE, IN ITS ENTRY: the composed status's note is the data's own (data_status's, of the same reads), whatever the work under way."""
        return s["note"] == data_status(now, facts=FX, edgar=ED, stale=None, **at)["note"]
    try:
        _w.update({"error": None, "last_ok": None, "started": None})
        passing(None)
        # no store, no dataset, worker syncing from zero -> syncing 0/2167, first-time setup
        passing("sync", 0, 2167)
        s = status(now, facts=FX, edgar=ED, store=dict(base, present=0, missing=["x"] * 2167, through=None), world_through=None, stale=None)
        if s["state"] != "syncing" or counts(s) != [("sync", 0, 2167, "sessions")] or s.get("first_time") is not True or s["world_through"] is not None or not own(s, store=dict(base, present=0, missing=["x"] * 2167, through=None), world_through=None):
            fails.append(f"syncing-from-zero: {s['state']} {s['work']} {s.get('first_time')} {s['note']}")
        passing("sync", 1500, 2167)
        s = status(now, facts=FX, edgar=ED, store=dict(base, present=1500, missing=["x"] * 667, through="2023-01-01"), world_through=None, stale=None)
        if s["state"] != "syncing" or counts(s) != [("sync", 1500, 2167, "sessions")] or s.get("first_time") is not True or not own(s, store=dict(base, present=1500, missing=["x"] * 667, through="2023-01-01"), world_through=None) or s["store"]["missing"] != 667:
            fails.append(f"syncing k/N, ITS COUNT SAID ONCE, IN ITS ENTRY: {s['note']} {s['work']} {s['store']}")
        # THE MOMENT CHECKED IS THE INSTANCE'S NOW: pinned (exchange_time._PINNED, as the rigs pin it) at 2025-12-13 00:00 New York, a status asked
        # without a now is stamped with that moment on the machine's clock face - never the wall clock's
        pin_was = XT._PINNED
        try:
            XT._PINNED = str(XT.et("2025-12-13", "00:00") // 1_000_000)
            s = status(facts=FX, edgar=ED, store=base, world_through="2026-08-17", stale=None)
            want = XT.now().astimezone().replace(tzinfo=None).isoformat(timespec="seconds")
        finally:
            XT._PINNED = pin_was
        if not str(s.get("checked", "")).startswith(want) or not want.startswith("2025-12-1"):
            fails.append(f"THE MOMENT CHECKED IS THE INSTANCE'S NOW: pinned at 2025-12-13 00:00 New York the status says checked {s.get('checked')}, not {want}")
        # A READ IS THE DERIVATION'S, NEVER THE WORK'S LAST ERROR: a status whose EDGAR read raises says it in that status, the work's error
        # stays as the work left it, and the next status that reads well says none
        import ingest as ingest_r
        import index_list as list_r

        def raises(*_a, **_k):
            raise RuntimeError("a read that fails (rigged)")
        was_r = (ingest_r.edgar_status, ingest_r.facts_status, ingest_r.store_status, list_r.read)
        work_was = _w["error"]
        try:
            passing(None)
            _w["error"] = None
            ingest_r.edgar_status = raises
            s_bad = status(now, facts=FX, store=base, world_through="2026-08-17", stale=None)
            work_err = _w["error"]
            ingest_r.edgar_status = was_r[0]
            s_good = status(now, facts=FX, edgar=ED, store=base, world_through="2026-08-17", stale=None)
            ingest_r.store_status = raises                          # the reach's own read failing: said in the work's status too, with the work's cadence
            s_store = status(now, facts=FX, edgar=ED, world_through="2026-08-17", stale=None)
            store_err = _w["error"]
        finally:
            ingest_r.edgar_status, ingest_r.store_status = was_r[0], was_r[2]
        if not (s_store["state"] == "failed" and (s_store["error"] or {}).get("where") == "store" and "retries every" in s_store["note"] and store_err is None):
            fails.append(f"A STORE READ THAT FAILS IS SAID IN THE WORK'S STATUS: {s_store['state']} {s_store['error']} {s_store['note']} | the work's error {store_err}")
        if not (s_bad["state"] == "failed" and (s_bad["error"] or {}).get("where") == "edgar" and "rigged" in s_bad["note"] and work_err is None
                and s_good["state"] == "current" and s_good["error"] is None):
            fails.append(f"A READ IS THE DERIVATION'S, NEVER THE WORK'S LAST ERROR: {s_bad['state']} {s_bad['error']} | the work's error {work_err} | next {s_good['state']} {s_good['error']}")
        # THE REACH IS THE DATA'S ALONE: at a moment before every revision of the S&P list the machine holds, the reach answers where the
        # data reaches with no fact of the work (WORK_KEYS) and reads neither the list nor the work's stores; a store read that fails is
        # said with no retry promised, and the next reach that reads well says none
        pin_was = XT._PINNED
        try:
            XT._PINNED = str(XT.et("2025-12-13", "00:00") // 1_000_000)
            ingest_r.edgar_status = ingest_r.facts_status = list_r.read = raises
            r_at = reach(store=dict(base, through="2025-12-12", target="2025-12-12"), world_through="2025-12-12")
            ingest_r.store_status = raises
            r_bad = reach(world_through="2025-12-12")
            ingest_r.store_status = was_r[2]
            r_next = reach(store=dict(base, through="2025-12-12", target="2025-12-12"), world_through="2025-12-12")
        finally:
            XT._PINNED = pin_was
            ingest_r.edgar_status, ingest_r.facts_status, ingest_r.store_status, list_r.read = was_r
            _w["error"] = work_was
            passing("sync", 1500, 2167)
        work_in = sorted(set(WORK_KEYS) & (set(r_at) | set(r_bad)))
        if not (r_at["state"] == "current" and r_at["error"] is None and not work_in
                and r_bad["state"] == "failed" and (r_bad["error"] or {}).get("where") == "store" and "retries" not in r_bad["note"]
                and r_next["state"] == "current" and r_next["error"] is None):
            fails.append(f"THE REACH IS THE DATA'S ALONE: {r_at['state']} {r_at['error']} work facts {work_in} | a failed store read {r_bad['state']} {r_bad['note']} | next {r_next['state']}")
        # one session behind, syncing 0/1: NOT first-time
        passing("sync", 0, 1)
        s = status(now, facts=FX, edgar=ED, store=dict(base, missing=["2026-08-18"], target="2026-08-18"), world_through="2026-08-17", stale=None)
        if s["state"] != "syncing" or s.get("first_time") is not False:
            fails.append(f"syncing 1: {s.get('first_time')} {s['note']}")
        # building
        passing("build")
        s = status(now, facts=FX, edgar=ED, store=dict(base, through="2026-08-18", target="2026-08-18"), world_through="2026-08-17", stale=None)
        if s["state"] != "building" or counts(s) != [("build", None, None, None)] or s["world_through"] != "2026-08-17" or not own(s, store=dict(base, through="2026-08-18", target="2026-08-18"), world_through="2026-08-17"):
            fails.append(f"building: {s}")
        s = status(now, facts=FX, edgar=ED, store=base, world_through=None, stale=None)
        if s["state"] != "building" or s["world_through"] is not None or not own(s, store=base, world_through=None):
            fails.append(f"first build: {s['note']}")
        # current
        passing(None)
        s = status(now, facts=FX, edgar=ED, store=base, world_through="2026-08-17", stale=None)
        if s["state"] != "current" or s["note"] != "" or s["error"] is not None:
            fails.append(f"current: {s}")
        # THE STATES OF A SESSION AFTER THE LAST HELD (AWAITING THE FEED), said in the one table (ingest.tail_said): each waits, none is a
        # fault - until the refresh could have asked and did not (_overdue), its own fault, said where its faults are
        import ingest
        tail_of = lambda state, at, shown=None: [dict({"session": "2026-08-18", "state": state, "at": at}, **({"shown": shown} if shown else {}))]
        for state_w, at_w, want_w in ((ingest.NOT_SETTLED, "2026-08-18T05:30:00", "settles at 08-18 05:30"),
                                      (ingest.NOT_ASKED, (now - _dt.timedelta(seconds=60)).isoformat(timespec="seconds"), "not asked yet (due since 08-18 17:59)"),
                                      (ingest.AWAITING, "2026-08-18T17:58:00", "not posted by the feed when asked at 08-18 17:58")):
            for shown_w, lead_w in ((None, "2026-08-18 "), ("2026-08-18T17:40:00", "2026-08-18 shown from the feed as of 08-18 17:40 · ")):
                s = status(now, facts=FX, edgar=ED, store=dict(base, target="2026-08-18", tail=tail_of(state_w, at_w, shown_w)), world_through="2026-08-17", stale=None)
                if s["state"] != "waiting" or lead_w + want_w not in s["note"] or s["error"] is not None or s["store"]["tail_said"] != ingest.tail_said(tail_of(state_w, at_w, shown_w)):
                    fails.append(f"waiting, {state_w}, shown {shown_w}: {s['state']} {s['note']} {s['error']}")
        # AN ASK IS OVERDUE ONLY WHEN THE REFRESH COULD HAVE ASKED AND DID NOT (_overdue): a pass under way spanning the due moment, however long, is no
        # fault; one that began after the due moment and ended with the session not asked is; an idle refresh past its cadence since the due moment is
        iso = lambda t: t.isoformat(timespec="seconds")
        due_w = iso(now - _dt.timedelta(seconds=3 * RETRY_S))
        cases_w = (("a long pass under way", "sync", iso(now - _dt.timedelta(seconds=4 * RETRY_S)), iso(now - _dt.timedelta(seconds=5 * RETRY_S)), False),
                   ("a pass begun after the due moment, ended", None, iso(now - _dt.timedelta(seconds=2 * RETRY_S)), iso(now - _dt.timedelta(seconds=60)), True),
                   ("a pass begun before it, ended a moment ago", None, iso(now - _dt.timedelta(seconds=4 * RETRY_S)), iso(now - _dt.timedelta(seconds=60)), False),
                   ("idle past its cadence", None, iso(now - _dt.timedelta(seconds=9 * RETRY_S)), iso(now - _dt.timedelta(seconds=8 * RETRY_S)), True))
        was_w = (_w["started"], _w["ended"])
        got_w = []
        try:
            for name_w, ph_w, st_w, en_w, want_w in cases_w:
                passing(ph_w)
                _w.update(started=st_w, ended=en_w)
                s = status(now, facts=FX, edgar=ED, store=dict(base, target="2026-08-18", tail=tail_of(ingest.NOT_ASKED, due_w)), world_through="2026-08-17", stale=None)
                said_w = "the ask of 2026-08-18 is overdue" in (s["error"] or {}).get("msg", "")
                got_w.append((name_w, said_w))
                if said_w != want_w or (want_w and s["state"] != "failed") or "overdue" in ((_w["error"] or {}).get("msg") or ""):
                    fails.append(f"AN ASK IS OVERDUE ONLY WHEN THE REFRESH COULD HAVE ASKED AND DID NOT - {name_w}: said {said_w}, {s['state']} {s['note']}")
        finally:
            passing(None)
            _w.update(started=was_w[0], ended=was_w[1])
        # WHAT THE PANES SHOW IS THE NEWEST SESSION SOMETHING HOLDS, THE EDGE BOUNDING IT; "BEHIND" IS THE BUILD RULE'S VERDICT (world.stale) ALONE
        # (2026-12-15, the mornings after a session): the clock pinned (exchange_time._PINNED) at each moment, the holdings as they stand then
        def at_w(day, hm, store_w, stale_w=None, world_w="2026-12-11"):
            pin_w = XT._PINNED
            try:
                XT._PINNED = str(XT.et(day, hm) // 1_000_000)
                return status(now, facts=FX, edgar=ED, store=dict(base, missing=[], **store_w), world_through=world_w, stale=stale_w)
            finally:
                XT._PINNED = pin_w
        feed_w = {"session": "2026-12-14", "state": ingest.NOT_SETTLED, "at": "2026-12-15T06:30:00", "shown": "2026-12-15T06:20:00"}
        reply_w = {"session": "2026-12-14", "asked": "2026-12-15T06:20:00"}
        cases_s = (("16:26 ET: the feed's reply holds 12-14", ("2026-12-14", "16:26"), dict(through="2026-12-11", target="2026-12-11", tail=[feed_w], reply=reply_w), None,
                    "2026-12-14 · the feed · settles at 12-15 06:30"),
                   ("11:00 New York of a session, its reply held", ("2026-12-15", "11:00"), dict(through="2026-12-14", target="2026-12-14", tail=[],
                    reply={"session": "2026-12-15", "asked": "2026-12-16T00:59:00"}), None, "2026-12-15 · the feed, 15 minutes behind"),
                   ("11:00 New York of a session, no reply", ("2026-12-15", "11:00"), dict(through="2026-12-14", target="2026-12-14", tail=[]), None, "2026-12-14 · settled"),
                   ("16:50 ET: the store holds 12-14 settled", ("2026-12-14", "16:50"), dict(through="2026-12-14", target="2026-12-14", tail=[]), None, "2026-12-14 · settled"),
                   ("20:00 ET: the same", ("2026-12-14", "20:00"), dict(through="2026-12-14", target="2026-12-14", tail=[]), None, "2026-12-14 · settled"),
                   ("00:01 ET: 12-14's slot ended, its records not yet seen through", ("2026-12-15", "00:01"), dict(through="2026-12-14", target="2026-12-14", tail=[]), None, "2026-12-14 · settled"),
                   ("16:26 ET, the feed silent: the newest held", ("2026-12-14", "16:26"), dict(through="2026-12-11", target="2026-12-11",
                    tail=[{"session": "2026-12-14", "state": ingest.AWAITING, "at": "2026-12-15T06:24:00"}]), None, "2026-12-11 · 2026-12-14 not posted by the feed when asked at 12-15 06:24 (asked again every 120 s)"))
        for name_s, (day_s, hm_s), store_s, stale_s, face_s in cases_s:
            s = at_w(day_s, hm_s, store_s, stale_s)
            if s["shows_said"] != face_s or s["state"] in ("behind", "missing", "failed") or "through" in s:
                fails.append(f"WHAT THE PANES SHOW, NEVER BEHIND UNLESS THE BUILD RULE SAYS - {name_s}: {s['state']} {s['shows_said']!r} {s['note']!r}")
        s = at_w("2026-12-15", "00:01", dict(through="2026-12-14", target="2026-12-14", tail=[]), ("matrix", "its records reach moved from its last candle"))
        if s["state"] != "behind" or "rebuilds next pass" not in s["note"] or not s["reaches_said"].startswith("the world's ended candles through 2026-12-11; the store's settled sessions through 2026-12-14"):
            fails.append(f"BEHIND IS THE BUILD RULE'S VERDICT, its promise said: {s['state']} {s['note']!r} {s['reaches_said']!r}")
        # THE VERDICT IS DERIVED AT EACH STATUS, NEVER KEPT: in one process a verdict, then the world rebuilt with no input moving, then none - the
        # status follows the rule, not a keeping of it; while a pass is under way it is not asked (its step is the state); and a piece of other
        # work under way with no pass - a size's cube laying - neither hides the verdict nor fakes it: the build rule reads the facts and the world
        # matrix, which a lay never writes, so it is asked and said as it is (behind when stale, current when not)
        was_ds, calls_ds, said_ds = dataset_stale, [], [("facts", "the store's sessions moved"), None]
        try:
            globals()["dataset_stale"] = lambda: (calls_ds.append(1), said_ds[min(len(calls_ds), 2) - 1])[1]
            s1 = status(now, facts=FX, edgar=ED, store=dict(base, tail=[]), world_through=base["through"])
            s2 = status(now, facts=FX, edgar=ED, store=dict(base, tail=[]), world_through=base["through"])
            passing("build")
            s3 = status(now, facts=FX, edgar=ED, store=dict(base, tail=[]), world_through=base["through"])
            passing(None)
            with doing("the universes' cube at one week", "laying from nothing") as lay_v:
                lay_v.said(3, 10, "names")
                s4 = status(now, facts=FX, edgar=ED, store=dict(base, tail=[]), world_through=base["through"], stale=("matrix", "rigged"))
                s5 = status(now, facts=FX, edgar=ED, store=dict(base, tail=[]), world_through=base["through"], stale=None)
        finally:
            globals()["dataset_stale"] = was_ds
        if s1["state"] != "behind" or s2["state"] != "current" or s3["state"] != "building" or len(calls_ds) != 2:
            fails.append(f"THE VERDICT IS DERIVED AT EACH STATUS, NEVER KEPT: {s1['state']} then {s2['state']}, under a pass {s3['state']}, asked {len(calls_ds)} times")
        if s4["state"] != "behind" or s5["state"] != "current" or counts(s4) != counts(s5) != [("laying from nothing", 3, 10, "names")]:
            fails.append(f"A LAY UNDER WAY NEITHER HIDES THE VERDICT NOR FAKES IT: stale {s4['state']}, not stale {s5['state']}, the work {s4['work']}")
        # WHAT MUST BE REBUILT IS THE WORK'S FACT: reach never asks the build rule - across every reach case (each state it derives), zero asks
        was_r, asks_r = dataset_stale, []
        try:
            globals()["dataset_stale"] = lambda: (asks_r.append(1), ("matrix", "rigged"))[1]
            states_r = [reach(now, store=st_r, world_through=w_r)["state"] for st_r, w_r in (
                (dict(base, tail=[]), base["through"]), (dict(base, tail=tail_of(ingest.NOT_SETTLED, iso(now))), base["through"]),
                (dict(base, present=2166, missing=["2026-08-15"]), "2026-08-14"), (dict(base, tail=[]), None))]
        finally:
            globals()["dataset_stale"] = was_r
        if asks_r or states_r != ["current", "waiting", "missing", "behind"]:
            fails.append(f"REACH NEVER ASKS THE BUILD RULE: {len(asks_r)} asks, states {states_r}")
        # ...but a store with a HOLE cannot rebuild: 'missing', a fault, naming the missing sessions (never a promised rebuild)
        s = status(now, facts=FX, edgar=ED, store=dict(base, present=2166, missing=["2026-08-15"], through="2026-08-17", target="2026-08-17"), world_through="2026-08-14", stale=None)
        if s["state"] != "missing" or "2026-08-15" not in s["note"] or "rebuilds next pass" in s["note"] or s["store"]["missing_first"] != ["2026-08-15"]:
            fails.append(f"hole: {s['state']} {s['note']} {s['store']}")
        # failed: an error recorded, idle -> failed with the message + cadence
        _w["error"] = {"where": "build", "msg": "StoreIncomplete: missing 3 sessions", "when": now.isoformat()}
        s = status(now, facts=FX, edgar=ED, store=base, world_through="2026-08-17", stale=None)
        if s["state"] != "failed" or "StoreIncomplete: missing 3 sessions" not in s["note"] or "5 min" not in s["note"]:
            fails.append(f"failed: {s['state']} {s['note']}")
        # ...but while a new pass is syncing, the chip shows the activity (the error stays attached)
        passing("sync", 0, 3)
        s = status(now, facts=FX, edgar=ED, store=base, world_through="2026-08-17", stale=None)
        if s["state"] != "syncing" or s["error"] is None:
            fails.append(f"syncing-with-error: {s['state']} {s['error']}")
        passing(None)
        _w["error"] = None
        # THE MARKET'S REPLY KEPT CURRENT: one thread however many passes; a feed error said once while it lasts; the next step asks again and a later error is said again
        import ingest
        steps, said_f = [], []
        real_ns, real_look = globals()["note_said"], FEED_LOOK
        import candle_store as cs_feed

        def rig_feed(piece=None):                           # THE FEED'S FAILED ASK IS ITS ANSWER (an Unread, never raised) - and a step that raises is said alike
            steps.append(1)
            if len(steps) <= 3:
                return {"a size": cs_feed.Unread(session="2026-08-18", asked=0, words="RuntimeError: Polygon 503 (rigged feed)")}
            if len(steps) == 5:
                raise RuntimeError("the reply's lock (rigged)")
            return {"a size": ("2026-08-18", 1)}
        ingest.live_feed = rig_feed
        reached_market = []                                 # THE REAL ASK OF THE MARKET'S REPLY, never made by this rig, to its last line (judged there)
        ingest.live_market = lambda *a, **k: reached_market.append(a)
        globals().update(note_said=lambda where, words: said_f.append((where, words)), FEED_LOOK=0.01)
        _feed(stop=lambda: len(steps) >= 6)
        first_f = _w["feed"]
        _feed()
        first_f.join(timeout=20)                            # THE RIG'S FEED ENDS, SEEN ENDED, before its hand ask is taken away
        if not (len(steps) == 6 and not first_f.is_alive() and said_f == [("the market's reply", "a size: RuntimeError: Polygon 503 (rigged feed)"), ("the market's reply", "RuntimeError: the reply's lock (rigged)")] and _w["feed"] is first_f):
            fails.append(f"the feed: {len(steps)} steps, said {said_f}")
        ingest.live_feed = lambda piece=None: {}            # the passes below start the feed as the duty does; its ask stays a hand's to the rig's end
        globals().update(note_said=real_ns, FEED_LOOK=real_look)
        # THE EVENTS FEED HAS ONE ASKER, THE PROCESS THAT KEEPS WHAT THE SOURCES SAY: hand sources, a hand look; no source is reached
        import events as events_r
        import rounds as rounds_r
        real_ev, grant_ev = (events_r.sources, events_r.ask_due, globals()["waits_on_person"]), paths._GRANT
        looks, words_ev, waiting = [], [], ["a setting is not given (rigged)"]

        def rig_look(srcs, owed, piece=None, log=None):
            words_ev.append(rounds_r.failing().get(EVENTS_ROUND))
            looks.append((srcs, owed))
            if len(looks) == 1:
                raise OSError("no room on the disk (rigged)")
        try:
            events_r.sources, events_r.ask_due = (lambda: "the rig's sources"), rig_look
            globals()["waits_on_person"] = lambda: waiting.pop() if waiting else None
            paths._GRANT = frozenset({paths.KEPT_WORD})
            none_ev = _events_feed(every=0.01, stop=lambda: len(looks) >= 3)
            reached_ev = []
            for get in (events_r._vendor_get, events_r._calendar_get):   # the real ways to a source, in a process that does not keep what they say
                try:
                    get("https://rig.invalid/")
                    reached_ev.append("asked")
                except events_r.NotTheAsker:
                    reached_ev.append("not asked")
            paths._GRANT = grant_ev
            t_ev = _events_feed(every=0.01, stop=lambda: len(looks) >= 3)
            if t_ev is not None:
                t_ev.join(timeout=20)
        finally:
            events_r.sources, events_r.ask_due, globals()["waits_on_person"] = real_ev
            paths._GRANT = grant_ev
        ok = (none_ev is None and reached_ev == ["not asked"] * 2 and t_ev is not None and not t_ev.is_alive() and len(looks) == 3 and all(x[1] is looks[0][1] for x in looks)
              and words_ev[0] is None and "no room on the disk (rigged)" in (words_ev[1] or "") and words_ev[2] is None and not waiting)
        print(("PASS  " if ok else "FAIL  ") + "THE EVENTS FEED HAS ONE ASKER: a process that does not hold the machine's cache starts none and cannot reach a source; the one that does looks again and again, "
              "asks nothing while a setting waits on a person, goes on after a look that raised, its round said failing until one passes, what it owes to the disk held from look to look",
              "" if ok else (none_ev, reached_ev, t_ev, len(looks), words_ev, waiting))
        if not ok:
            fails.append("the events feed")
        # THE MACHINE'S WORK IS NEVER A RIG'S: from here every pass runs over hand layers; the machine's own writers - the memberships, the
        # cubes, the store's files, the world's build, the newest candles' check against the vendor, the archive's candles, the sync - are guarded, and a call that reaches one is a failure
        import world as world_rig
        import candle_store as cs_rig
        guard_calls = []

        def guard(name):
            return lambda *a, **k: guard_calls.append(name)
        me = sys.modules[__name__]
        guarded = [(me, "_books"), (me, "check_newest"), (world_rig, "keep_members"),(world_rig, "bring_up_cubes"), (world_rig, "lay_cubes"), (world_rig, "build"), (cs_rig, "bring_up"), (ingest, "sync_candles"), (ingest, "sync")]
        guards_was = [(m, n, getattr(m, n)) for m, n in guarded]
        for m, n in guarded:
            setattr(m, n, guard("%s.%s" % (m.__name__, n)))
        # THE CUBES BEFORE THE BOOKS: a book reads the cubes
        order_c, bring_was, books_was, cubes_was, up_was, lay_was, lays_was, fetch_was, wants_was = [], world_rig.bring_up_cubes, globals()["_books"], _w.get("cubes"), cs_rig.bring_up, world_rig.lay_cubes, _w.get("lays"), globals()["_fetch_wants"], _w.get("wants")
        books_ran, stood_c, said_c = threading.Event(), [], []
        world_rig.lay_cubes = lambda asked, log=None, piece=None: stood_c.append((books_ran.wait(10.0), dict(asked)))     # a lay that does not end until the books have run: in the loop, this would wait the whole time
        globals()["_fetch_wants"] = lambda: {"cubes": {"a size": {"pid": 7, "job": "j", "at": "then"}}, "files": [["a size", "a name"]]}
        _w["wants"], files_was = {}, _w.get("file_wants")
        _w["file_wants"] = set()
        said_q, said_f = _asked_cubes(said_c.append)
        globals()["_fetch_wants"] = lambda: (_ for _ in ()).throw(OSError("the server restarting"))
        said_q2, _said_f2 = _asked_cubes(said_c.append)
        globals()["_fetch_wants"] = lambda: {"cubes": {"a size": {"pid": 7, "job": "j", "at": "then"}}, "files": [["a size", "a name"]]}
        world_rig.bring_up_cubes = lambda asked, log=None, piece=None: order_c.append("cubes")
        asked_files_c = []
        cs_rig.bring_up = lambda log=None, asked=(): (order_c.append("files"), asked_files_c.append(list(asked)), {"failed": 0})[2]
        book_stands = threading.Event()
        globals()["_books"] = lambda log: (order_c.append("books"), books_ran.set(), book_stands.wait(10.0))
        _w["cubes"], _w["lays"] = None, None
        _cubes()
        _w["cubes"].join(10)
        _w["lays"].join()
        cube_free = not _w["cubes"].is_alive() and _w["books"].is_alive()   # a book still running holds no cube thread
        _cubes()
        _w["cubes"].join(10)
        _w["lays"].join()
        one_book = order_c.count("cubes") == 2 and order_c.count("books") == 1    # the next pass's cubes beside the book that stands, and no second book
        book_stands.set()
        _w["books"].join(10)
        world_rig.bring_up_cubes, _w["cubes"], cs_rig.bring_up, world_rig.lay_cubes, _w["lays"] = bring_was, cubes_was, up_was, lay_was, lays_was
        globals()["_fetch_wants"] = fetch_was
        for k_, v_ in (("wants", wants_was), ("file_wants", files_was)):   # the queue as the rig found it: absent stays absent, never None
            if v_ is None:
                _w.pop(k_, None)
            else:
                _w[k_] = v_
        globals()["_books"] = books_was
        guards_was.append((me, "_cubes", globals()["_cubes"]))         # the cubes' own pass, proven above on hand layers: from here a guard too
        globals()["_cubes"] = guard("refresh._cubes")
        # A WORLD THAT STANDS GETS ITS DERIVATIONS FIRST: the real pass over hand layers, each way through it
        import ingest as ingest_o
        import audit_data as audit_o
        order_p, was_o = [], (ingest_o.sync, ingest_o.store_status, world_rig.build, world_rig.keep_members, audit_o.run, globals()["_cubes"], globals()["_candles"], globals()["_feed"], globals()["dataset_stale"], globals()["dataset_through"], globals()["write_data"], dict(_w))
        ingest_o.sync = lambda progress=None: {}
        store_o = [{"missing": 0, "present": 1}]
        ingest_o.store_status = lambda: store_o[0]
        world_rig.build = lambda progress=None, holds=None: (order_p.append("build"), {})[1]
        globals()["check_newest"] = lambda: order_p.append("newest")   # the check after a build, its own proof below on a hand world
        world_rig.keep_members = lambda log=None: order_p.append("memberships")
        audit_o.run = lambda: (order_p.append("audit"), (0, 0, None))[1]
        globals()["_cubes"] = lambda: order_p.append("cubes")
        globals()["_candles"] = lambda prog: order_p.append("archive")
        globals()["_feed"] = globals()["write_data"] = lambda: None
        stale_o = [("facts", "rigged")]
        globals()["dataset_stale"], globals()["dataset_through"] = (lambda: stale_o[0]), (lambda: "a moment")
        _worker()
        built_o = list(order_p)
        order_p.clear()
        stale_o[0] = None
        _worker()
        current_o = list(order_p)
        order_p.clear()
        store_o[0] = {"missing": 1, "present": 1}
        _worker()
        missing_o = list(order_p)
        ingest_o.sync, ingest_o.store_status, world_rig.build, world_rig.keep_members, audit_o.run, globals()["_cubes"], globals()["_candles"], globals()["_feed"], globals()["dataset_stale"], globals()["dataset_through"], globals()["write_data"] = was_o[:11]
        globals()["check_newest"] = guard("refresh.check_newest")
        _w.clear()
        _w.update(was_o[11])
        if built_o != ["build", "newest", "memberships", "cubes", "audit", "archive"] or current_o != ["memberships", "cubes", "archive"] or missing_o != ["memberships", "cubes"]:
            fails.append(f"a world that stands gets its derivations first: {built_o} {current_o} {missing_o}")
        if order_c[:3] != ["files", "cubes", "books"]:
            fails.append(f"the cubes before the books: {order_c}")
        if not (cube_free and one_book):
            fails.append(f"a book held the next cube pass, or two books ran: {cube_free} {one_book} {order_c}")
        if stood_c[:1] != [(True, {"a size": {"pid": 7, "job": "j", "at": "then"}})]:
            fails.append(f"a lay held the cubes and the books, or the queue did not reach it: {stood_c}")
        if asked_files_c[:1] != [[("a size", "a name")]] or said_f != {("a size", "a name")}:
            fails.append(f"the files asked for did not reach the bring-up: {asked_files_c} {said_f}")
        if "a size" not in said_q or said_q2 is not said_q or sum("asked for, " in x for x in said_c) != 1 or not any("did not answer" in x for x in said_c):
            fails.append(f"the queue of cubes asked for: {said_q} {said_c}")
        import index_list as _il
        _il.INDEX_LIST = Path(scratch.folder(prefix="orchard-refresh-rig-list-"))   # the rig's own list: a hand revision written at moment 1 in the machine's store would be the list every earlier instance reads
        _il.refresh(_il.Hand({_il.PAGES["members"]: (1, 1, _il.members_page([("AAA", "A Co", "Energy", "1")])), _il.PAGES["changes"]: (2, 1, _il.changes_page([("January 3, 2020", "AAA", "A Co", "", "")]))}))   # the list a pass has read before its worker
        # a raised failure inside the worker lands as failed with the message
        import rounds as _rnd
        real_sync = ingest.sync
        ingest.sync = lambda progress=None: (_ for _ in ()).throw(RuntimeError("Polygon 503 (rigged)"))
        try:
            _worker()
        finally:
            ingest.sync = real_sync
        s = status(now, facts=FX, edgar=ED, store=base, world_through="2026-08-17", stale=None)
        if s["state"] != "failed" or "RuntimeError: Polygon 503 (rigged)" not in s["note"] or s["error"]["where"] != "sync":
            fails.append(f"raised failure: {s['state']} {s['note']} {s['error']}")
        said_raised = _rnd.failing().get("refresh", "")
        if "Polygon 503 (rigged)" not in said_raised:
            fails.append(f"A PASS THAT RAISES IS SAID AT ONCE: the refresh's round word is not failing: {_rnd.failing()}")
        import settings as _st_p
        ingest.sync = lambda progress=None: (_ for _ in ()).throw(_st_p.Missing("the setting RIG_KEY is not given: put RIG_KEY=... in a file (rigged)"))
        try:
            _worker()
        finally:
            ingest.sync = real_sync
        s_p = status(now, facts=FX, edgar=ED, store=base, world_through="2026-08-17", stale=None)
        if s_p["state"] != "failed" or not s_p["note"].startswith("sync failed: the setting RIG_KEY is not given: put RIG_KEY=... in a file (rigged)"):
            fails.append(f"A FAILURE THAT WAITS ON A PERSON IS SAID IN ITS OWN WORDS: a setting Missing in the pass lands in the status in the words written for that person (no class name): {s_p['state']} {s_p['note']} {s_p['error']}")
        # WHETHER THE WORLD'S MAKING WAITS ON A PERSON, asked now of the settings as this process reads them: the settings' own sentence when the vendor's key is not given, None when it is - in the file or in the environment; the filings' contact is not the making's need
        key_was_p, contact_was_p, root_was_p = _os.environ.pop("POLYGON_API_KEY", None), _os.environ.pop("SEC_CONTACT", None), _st_p.ROOT
        _st_p.ROOT = Path(scratch.folder(prefix="orchard-refresh-rig-settings-"))
        try:
            w_none = waits_on_person()
            (_st_p.ROOT / ".env").write_text("POLYGON_API_KEY=rig-key-zq81\n", encoding="utf-8")
            w_file = waits_on_person()
            (_st_p.ROOT / ".env").write_text("", encoding="utf-8")
            _os.environ["POLYGON_API_KEY"] = "rig-key-zq82"
            w_env = waits_on_person()
        finally:
            _st_p.ROOT = root_was_p
            for n_p, v_p in (("POLYGON_API_KEY", key_was_p), ("SEC_CONTACT", contact_was_p)):
                _os.environ.pop(n_p, None)
                if v_p is not None:
                    _os.environ[n_p] = v_p
        if w_none != _st_p.sentence(("POLYGON_API_KEY",), _st_p.machine_file()) or w_file is not None or w_env is not None:
            fails.append(f"THE WORLD'S MAKING WAITS ON A PERSON ONLY WHILE ITS KEY IS NOT GIVEN, said in the settings' sentence (the filings' contact not given all along): not given {w_none!r} · in the file {w_file!r} · in the environment {w_env!r}")
        # a stale sync error must not outlive a CLEAN sync: previous pass failed (HTTP 502), this pass's sync is clean but the
        # store has a hole it waits on (the worker returns before build) -> the state is the hole's ('missing'), not the old error's 'failed'
        _w["error"] = {"where": "sync", "msg": "2026-08-18: HTTP 502", "when": now.isoformat()}
        real_sync, real_store, real_stands, real_through = ingest.sync, ingest.store_status, globals()["_world_stands"], globals()["dataset_through"]
        ingest.sync = lambda progress=None: {"errors": [], "changed": False}
        ingest.store_status = lambda root=None, target=None: dict(base, present=2166, missing=["2026-08-15"], target="2026-08-17")
        globals()["dataset_through"] = lambda: "2026-08-17"   # a hand world stands, whatever the machine holds
        globals()["_world_stands"] = lambda: None          # ...and its derivations are a hand's: the machine's memberships, cubes and files are the refresh's own work, never a rig's
        try:
            _worker()
        finally:
            ingest.sync, ingest.store_status = real_sync, real_store
            globals()["_world_stands"], globals()["dataset_through"] = real_stands, real_through
        s = status(now, facts=FX, edgar=ED, store=dict(base, present=2166, missing=["2026-08-15"], target="2026-08-17"), world_through="2026-08-14", stale=None)
        if s["state"] != "missing" or s["error"] is not None:
            fails.append(f"stale sync error survived a clean sync: {s['state']} {s['error']}")
        if "refresh" in _rnd.failing():
            fails.append(f"...and the next pass that ends without raising clears it: {_rnd.failing()}")
        # A PASS THAT DOES NOT HOLD THE ARCHIVE WAITS ON IT FOR A HOLE ALONE: a session after the last held (not asked yet, awaiting the feed)
        # is its writer's to ask and blocks nothing - the pass goes on, its world through the last held; a session lacking before the last
        # held is paths.Behind("archive")
        real = (ingest.store_status, globals()["dataset_stale"], globals()["_world_stands"], globals()["dataset_through"], paths._GRANT)
        paths._GRANT = frozenset({paths.KEPT_WORD})
        globals()["dataset_stale"], globals()["_world_stands"], globals()["dataset_through"] = (lambda: ("facts", "rigged")), (lambda: None), (lambda: "2026-08-17")
        behind_w = []
        try:
            for case_w, st_w in (("tail", dict(base, tail=tail_of(ingest.NOT_ASKED, "2026-08-18T05:30:00"), target="2026-08-18")),
                                 ("hole", dict(base, present=2166, missing=["2026-08-15"], target="2026-08-17"))):
                ingest.store_status = lambda root=None, target=None, st_w=st_w: st_w
                _w["error"] = None
                _worker()
                behind_w.append((case_w, (_w["error"] or {}).get("behind")))
            _w["error"] = None
        finally:
            ingest.store_status, globals()["dataset_stale"], globals()["_world_stands"], globals()["dataset_through"], paths._GRANT = real
        if behind_w != [("tail", None), ("hole", "archive")]:
            fails.append(f"A PASS THAT DOES NOT HOLD THE ARCHIVE WAITS ON IT FOR A HOLE ALONE: {behind_w}")
        # THE CANDLES THAT MUST EXIST (2026-10-08): a clean sync with a current dataset asks the universe's 1-minute candles, once a pass
        asked_c = []
        real = (ingest.sync, ingest.store_status, ingest.sync_candles, globals()["dataset_stale"], globals()["candle_stretches"], globals()["_world_stands"])
        globals()["_world_stands"] = lambda: None          # a hand world: no derivations to make
        ingest.sync = lambda progress=None: {"errors": [], "changed": False}
        ingest.store_status = lambda root=None, target=None: dict(base, missing=[])
        globals()["dataset_stale"] = lambda: None
        globals()["candle_stretches"] = lambda: [("AAA", "2026-08-03", "2026-08-17")]
        ingest.sync_candles = lambda size, stretches, progress=None: asked_c.append((size, stretches)) or {"size": size, "work": 1, "asked": 1, "kept": 1, "left": 0, "errors": [], "aborted": False, "budget_spent": False}
        try:
            _worker()
        finally:
            ingest.sync, ingest.store_status, ingest.sync_candles = real[:3]
            globals()["dataset_stale"], globals()["candle_stretches"], globals()["_world_stands"] = real[3:]
        if asked_c != [("1minute", [("AAA", "2026-08-03", "2026-08-17")])] or (_w.get("candles") or {}).get("kept") != 1:
            fails.append(f"a current dataset did not ask the universe's 1-minute candles: {asked_c} {_w.get('candles')}")
        # note_error from a caller
        _w["error"] = None
        note_error("page-load", ValueError("boom"))
        s = status(now, facts=FX, edgar=ED, store=base, world_through="2026-08-17", stale=None)
        if s["state"] != "failed" or "ValueError: boom" not in s["note"]:
            fails.append(f"note_error: {s['note']}")
        # the status file itself: JSON, atomic write, has the derived keys
        _w["error"] = None
        write_data()
        write_work()
        j = served()
        for k in ("state", "world_through", "shows", "shows_said", "reaches_said", "target", "checked", "store", "work", "error", "retry_s", "note"):
            if k not in j:
                fails.append(f"the status served lacks {k}")
        # ---- THE FACTS in the status
        # prices complete, the worker fetching reference facts from zero -> syncing, facts counts, first-time setup
        passing("sync", 100, 24000, "facts")
        _w["error"] = None
        s = status(now, edgar=ED, store=base, world_through="2026-08-17", stale=None, facts={"expected": 24000, "present": 0, "missing": 24000, "missing_first": ["A", "AA", "AAA"]})
        if s["state"] != "syncing" or counts(s) != [("sync", 100, 24000, "facts")] or s.get("first_time") is not True or "100 of 24000" in s["note"]:
            fails.append(f"facts-syncing: {s['state']} {s['work']} {s.get('first_time')} {s['note']}")
        # idle, prices current, 3 reference records missing -> NOT current: waiting, naming them
        passing(None)
        s = status(now, edgar=ED, store=base, world_through="2026-08-17", stale=None, facts={"expected": 24000, "present": 23997, "missing": 3, "missing_first": ["SPCX", "XYZ", "ZZT"]})
        if s["state"] != "waiting" or "reference facts missing for 3 of 24000" not in s["note"] or "SPCX" not in s["note"] or s["facts"]["missing"] != 3:
            fails.append(f"facts-missing: {s['state']} {s['note']} {s['facts']}")
        # facts complete -> current
        s = status(now, edgar=ED, store=base, world_through="2026-08-17", stale=None, facts=FX)
        if s["state"] != "current" or s["facts"] != {"expected": 24000, "present": 24000, "missing": 0, "missing_first": []}:
            fails.append(f"facts-complete: {s['state']} {s['facts']}")
        # ---- THE EDGAR STORES in the status: prices + reference complete, 157 earnings-date records missing -> waiting, named
        passing(None)
        _w["error"] = None
        s = status(now, store=base, world_through="2026-08-17", stale=None, facts=FX, edgar={"expected": 692, "earn_present": 535, "earn_missing": 157, "quarters_present": 692, "quarters_missing": 0})
        if s["state"] != "waiting" or "157 earnings-date" not in s["note"] or s["edgar"]["earn_missing"] != 157:
            fails.append(f"edgar-missing: {s['state']} {s['note']} {s['edgar']}")
        # the worker on the quarterly-filings phase -> syncing with that phase's own label
        passing("sync", 40, 692, "quarterly filings")
        s = status(now, store=base, world_through="2026-08-17", stale=None, facts=FX, edgar=ED)
        if s["state"] != "syncing" or "40 of 692" in s["note"] or s.get("first_time") is not False or counts(s) != [("sync", 40, 692, "quarterly filings")]:
            fails.append(f"edgar-syncing: {s['state']} {s['note']} {s['work']}")
        passing(None)
        # THE SUITE'S COPY OF THE WORK'S KEYS AGREES (selftest.js reads a server that does no data work for them): a copy that drifts fails here
        import re as _re
        copy_k = _re.search(r'const workSaid = live \? \[([^\]]*)\]', (ROOT / "app" / "selftest.js").read_text(encoding="utf-8"))
        if copy_k is None or [x.strip().strip('"') for x in copy_k.group(1).split(",")] != list(WORK_KEYS):
            fails.append(f"THE SUITE'S COPY OF WORK_KEYS AGREES: {copy_k and copy_k.group(1)} against {WORK_KEYS}")
        # THE WORK UNDER WAY IS A LIST, ONE ORDER FOR EVERY READER: idle is none; a lay beside a pass is two entries with their counts, by
        # when each began; the pass's step is the state; both gone, idle again
        s_idle = status(now, facts=FX, edgar=ED, store=base, world_through="2026-08-17", stale=None)
        with doing("the pass", "sync", "syncing") as pa:
            _w["pass"] = pa
            pa.said(5, 10, "sessions")
            with doing("the universes' cube at one week", "laying from nothing") as la:
                la.said(2, 9, "names")
                s_two = status(now, facts=FX, edgar=ED, store=base, world_through="2026-08-17", stale=None)
            _w["pass"] = None
        s_after = status(now, facts=FX, edgar=ED, store=base, world_through="2026-08-17", stale=None)
        if s_idle["work"] != [] or s_after["work"] != [] or s_two["state"] != "syncing" or counts(s_two) != [("sync", 5, 10, "sessions"), ("laying from nothing", 2, 9, "names")]:
            fails.append(f"THE WORK UNDER WAY IS A LIST: idle {s_idle['work']}, a lay beside a pass {s_two['state']} {s_two['work']}, after {s_after['work']}")
        # ...TWO PIECES BEGUN IN ONE INSTANT keep one order, their birth's, at every read
        with doing("a") as qa, doing("b") as qb:
            qb.since_ns = qa.since_ns
            reads_o = [[e["work"] for e in work_under_way()] for _ in range(5)]
            with _pieces["lock"]:
                _pieces["list"].reverse()                          # however the registry happens to hold them
            reads_o += [[e["work"] for e in work_under_way()] for _ in range(5)]
        if any(r_o != ["a", "b"] for r_o in reads_o):
            fails.append(f"TWO PIECES BEGUN IN ONE INSTANT KEEP ONE ORDER: {reads_o}")
        # ...A RATE IS A FACT OF A COUNT: a step's count begins with it, so a second step's count is timed from its own beginning, never the piece's
        with doing("the pass", "sync") as pr_:
            pr_.said(1, 10, "sessions")
            first_c = pr_.count["since_ns"]
            _time.sleep(0.05)
            t_build = _time.time_ns()
            pr_.at("build")
            none_c = pr_.count
            pr_.said(1, 100, "securities identified")
            second_c = pr_.count["since_ns"]
            pr_.said(2, 100, "securities identified")
            same_c = pr_.count["since_ns"]
        if not (none_c is None and second_c >= t_build > first_c and same_c == second_c and pr_.since_ns <= first_c):
            fails.append(f"A RATE IS A FACT OF A COUNT: first {first_c}, the step began {t_build}, its count {none_c} then {second_c}, a later count {same_c}")
        # ...AN ENTRY IS GONE WHEN ITS WORK RAISES
        try:
            with doing("a piece that raises") as qr:
                raise ValueError("rigged")
        except ValueError:
            pass
        if qr in _pieces["list"] or any(e["work"] == "a piece that raises" for e in work_under_way()):
            fails.append("AN ENTRY IS GONE WHEN ITS WORK RAISES: it stands")
        # THE ONE WRITER OF THE WORK: a piece begun and ended written at once; thirty counts within a second written at most twice by the writer's
        # thread, the last after the last count - AND A COUNT TICK DERIVES NO STATUS: the data's facts and the build rule asked not once through it
        writes_w, data_n, stale_n = [], [], []
        ww_was, dd_was, ds_was2 = globals()["write_work"], globals()["data_status"], globals()["dataset_stale"]
        globals()["_moved"], globals()["write_work"] = moved_was, (lambda: writes_w.append(_time.time()))
        globals()["data_status"] = lambda *a, **k: (data_n.append(1), dd_was(*a, **k))[1]
        globals()["dataset_stale"] = lambda: (stale_n.append(1), None)[1]
        try:
            with doing("a lay of thirty names") as qm:
                begun_w = len(writes_w)
                for i_m in range(30):
                    qm.said(i_m, 30, "names")
                    _time.sleep(0.02)
                last_m = _time.time()
                _time.sleep(1.5)
                counted_w = len(writes_w) - begun_w
            ended_w = len(writes_w) - begun_w - counted_w
            _time.sleep(1.2)
        finally:
            globals()["_moved"], globals()["write_work"], globals()["data_status"], globals()["dataset_stale"] = (lambda at_once: None), ww_was, dd_was, ds_was2
        if not (begun_w == 1 and 1 <= counted_w <= 2 and ended_w == 1 and writes_w[-2] >= last_m and len(writes_w) == begun_w + counted_w + ended_w and not data_n and not stale_n):
            fails.append(f"THE ONE WRITER OF THE WORK, AND A TICK DERIVES NO STATUS: begun {begun_w}, counts {counted_w}, ended {ended_w} of {len(writes_w)} writes "
                         f"at {[round(w_ - last_m, 2) for w_ in writes_w]}; the data derived {len(data_n)} times, the build rule asked {len(stale_n)}")
        # THE DATA'S FACTS NEVER SAY A WORD OF THE WORK: derived under a pass they say the data's own state; composed with a work list whose pass has
        # ended, the status says the data's word, whatever the data's file holds; with the pass, the pass's
        passing("build")
        d_p = data_status(now, facts=FX, edgar=ED, store=base, world_through="2026-08-17", stale=None)
        w_p = work_under_way()
        passing(None)
        w_e = work_under_way()
        c_p, c_e = composed(d_p, w_p), composed(d_p, w_e)
        c_odd = composed(dict(d_p, state="failed", note="a file of another moment"), w_e)
        if d_p["state"] in ("syncing", "building") or "work" in d_p or c_p["state"] != "building" or c_e["state"] != d_p["state"] or c_odd["state"] != "failed" or c_odd["note"] != "a file of another moment":
            fails.append(f"THE DATA'S FACTS NEVER SAY A WORD OF THE WORK: derived under a pass {d_p['state']}, composed with it {c_p['state']}, after it {c_e['state']}, an odd file {c_odd['state']}")
        # /datastatus'S STATUS IS THE COMPOSED ONE: what the refresh serves for its two files is composed of exactly them
        with doing("a size's cube", "laying from nothing") as qd:
            qd.said(4, 9, "names")
            write_data()
            write_work()
            served_d = served()
            files_d = composed(fileio.read_json(state_file("status")), fileio.read_json(state_file("work")))
        if served_d != files_d or counts(served_d) != [("laying from nothing", 4, 9, "names")]:
            fails.append(f"WHAT IS SERVED IS THE COMPOSED STATUS OF THE TWO FILES: {served_d.get('work')} against {files_d.get('work')}")
    finally:
        globals()["_moved"] = moved_was
        import index_list as _il_back
        _il_back.INDEX_LIST = paths.INDEX_LIST
        for m, n, f in locals().get("guards_was") or []:
            setattr(m, n, f)
        if locals().get("guard_calls"):
            fails.append(f"THE MACHINE'S WORK IS NEVER A RIG'S: a pass reached {sorted(set(guard_calls))}")
        _w.clear(); _w.update(saved)
    # THE NEWEST CANDLES AGAINST THE VENDOR'S: the check writes what differed and the world it read; a check that cannot run says why, and the alert's sentence reads it
    import dataset_query as _dqn
    import world as _wn
    import scratch
    load_was, diff_was = _dqn._load, _wn.newest_differs

    def no_world():
        raise RuntimeError("the world matrix is not built yet")
    with scratch.block() as tdn:
        pn = Path(tdn) / "newest.json"
        try:
            _dqn._load = lambda: {"matrix": {"facts_built": "F", "file": "M.bin"}}
            _wn.newest_differs = lambda ds_: [{"t": "S@1", "ticker": "S", "start": 1, "served": 1.0, "vendor": 72.0, "factor": 1 / 72}]
            red = check_newest(pn)
            said_red = newest_wrong(pn)
            _wn.newest_differs = lambda ds_: []
            green = check_newest(pn)
            said_green = newest_wrong(pn)
            _dqn._load = no_world
            gone = check_newest(pn)
            said_gone = newest_wrong(pn)
        finally:
            _dqn._load, _wn.newest_differs = load_was, diff_was
    if not (red["differs"][0]["t"] == "S@1" and red["facts_built"] == "F" and red["matrix"] == "M.bin" and "S@1 (S) x0.0138889: $1 served, the vendor's $72" in (said_red or "")
            and green["differs"] == [] and said_green is None and "not built yet" in gone.get("error", "") and "could not be made" in (said_gone or "")):
        fails.append(f"the newest check: {red} {said_red} {green} {said_green} {gone} {said_gone}")
    # THE SAVED STRATEGIES' BOOKS ARE MADE WITH THE WORLD: every saved strategy over a universe whose words name their own candles is asked of
    # the engine with that size, in this process; a list is no book, a strategy reading the chart's candles is the chart's to ask; an error is a line
    import rules as RL
    import rule_strategy as RS
    import saved_strategies as _ss
    import strategy as _eng
    asks, lines = [], []

    def made(spec, res):
        asks.append((spec, res))
        if spec == "rule:e":
            raise ValueError("no such universe")
        return {"instruments": ["A", "B"], "fills": {"A": [1, 2]}}
    was = (_ss.every, RL.decode, RS.own_res, _eng.book_fills)
    try:
        _ss.every = lambda path=None: {"u": {"universe": {"kind": "sp500"}, "spec": "rule:u"}, "l": {"universe": {"list": ["QQQ"]}, "spec": "rule:l"},
                                       "c": {"universe": {"kind": "world"}, "spec": "rule:c"}, "g": {"universe": {"lineages": {}, "avg": "rebal"}, "spec": "rule:g"},
                                       "e": {"universe": {"kind": "sp500"}, "spec": "rule:e"}}
        RL.decode = lambda spec: {"own": {"rule:u": "1D", "rule:c": None, "rule:g": "4h", "rule:e": "1D"}[spec]}
        RS.own_res = lambda rule: rule["own"]
        _eng.book_fills = made
        _books(lines.append)
    finally:
        _ss.every, RL.decode, RS.own_res, _eng.book_fills = was
    ok = sorted(asks) == [("rule:e", "1D"), ("rule:g", "4h"), ("rule:u", "1D")] \
        and sum("stands: 2 instruments, 2 trades" in ln for ln in lines) == 2 and any("'c'" in ln and "the chart's to ask" in ln for ln in lines) \
        and any("'e'" in ln and "no such universe" in ln for ln in lines) and not any("'l'" in ln for ln in lines)
    print(("PASS  " if ok else "FAIL  ") + "THE SAVED STRATEGIES' BOOKS ARE MADE WITH THE WORLD: the universe strategies made by the engine in this process at their own size (u at 1D, g the lifelong clusters at 4h), "
          "a list never, a strategy reading the chart's candles said to be the chart's to ask, a refused book a line", (asks, lines) if not ok else "")
    if not ok:
        fails.append("books")
    import scratch
    td = Path(scratch.folder(prefix="orchard-refresh-"))
    rig_state = paths.STATE
    try:
        paths.STATE = td                               # a state with no status yet: the passes' own
        made, t = [], [1000.0]
        import index_list as _in
        was_mirror, was_worker = _in.refresh, globals()["_worker"]
        _in.refresh = lambda: None
        state = {"pass": False}
        during = []

        def one():
            made.append(t[0])
            during.append(state["pass"])
            if len(made) == 3:
                main()                                 # an ask while a pass runs is that pass
        globals()["_worker"] = one
        steps = [0]

        def script():
            steps[0] += 1
            if steps[0] == 2:
                main()                                 # a page load asks
            if steps[0] == 4:
                t[0] += RETRY_S                        # the cadence
            if steps[0] == 6:
                t[0] += RETRY_S / 2                    # nothing asked, not yet its time
            return steps[0] >= 8
        _passes(state, clock=lambda: t[0], pause=0.0, stop=script)
        globals()["_worker"], _in.refresh = was_worker, was_mirror
        had_file = served().get("state") is not None
        ok = len(made) == 3 and all(during) and not state["pass"] and had_file
        print(("PASS  " if ok else "FAIL  ") + "ONE PASS AT A TIME: at the start, when a page load asks, at the cadence; an ask while a pass runs is that pass, half the cadence with no ask is none; the status file stands before any page asks, and served() reads it", (made, during, had_file) if not ok else "")
        if not ok:
            fails.append("the passes")
    finally:
        paths.STATE = rig_state
    leash = ("import sys, time; import refresh, procs; refresh.RETRY_S = 10 ** 9; heads = iter(['a'] + ['a'] * %d + ['b'] * 1000); procs.head = lambda root: next(heads)\n"
             "n = [0]\n"
             "def one():\n    import numpy, world, candle_store, ctypes; k = ctypes.WinDLL('kernel32'); k.GetCurrentProcess.restype = ctypes.c_void_p; k.GetPriorityClass.argtypes = [ctypes.c_void_p]; n[0] += 1; print('pass', n[0], hex(k.GetPriorityClass(k.GetCurrentProcess())), *n[1:], flush=True)\n"   # the libraries' first import inside the pass, its threads already running, as in the real process (2026-11-04: a pipe's reader thread had stalled live's first import of numpy; a rig that imported first could not see it)
             "refresh._worker = one\n"
             "import index_list; index_list.refresh = lambda: None; refresh._events_feed = lambda: n.append('beside the events feed'); refresh.runs = lambda stage: True\n"   # the pass's first step asks the public tables, the events' feed its sources: never from a rig (here the feed's start alone is seen)
             "real = refresh._leash\n"
             "refresh._leash = lambda st: real(st, every=0.05, head_every=0.1)\n"
             "refresh._process()\n")
    import procs as procs_
    sup = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    pr = subprocess.Popen([sys.executable, "-c", leash % (10 ** 6,)], stdout=subprocess.PIPE, cwd=str(HERE), text=True, env=dict(_os.environ, ORCHARD_STATE=str(td), ORCHARD_SUP_PID=procs_.said(procs_.of(sup.pid))))   # its state the rig's
    first = pr.stdout.readline().strip()
    sup.kill()
    try:
        gone = pr.wait(timeout=20)
    except subprocess.TimeoutExpired:
        pr.kill()
        gone = None
    pr2 = subprocess.Popen([sys.executable, "-c", leash % (2,)], stdout=subprocess.PIPE, cwd=str(HERE), text=True, env=dict(_os.environ, ORCHARD_STATE=str(td)))
    try:
        code2 = pr2.wait(timeout=30)
    except subprocess.TimeoutExpired:
        pr2.kill()
        code2 = None
    ok = first == "pass 1 %s beside the events feed" % hex(env.priority_class()) and gone == 0 and code2 == RELOAD_EXIT
    print(("PASS  " if ok else "FAIL  ") + "THE REFRESH IS ITS OWN PROCESS: a real process starts the events feed and makes its first pass where its starter stands (the supervisor names it the machine's, below normal), read back from the system, ends when the supervisor is gone, and exits 'code changed' for the supervisor to start it again", (first, gone, code2) if not ok else "")
    if not ok:
        fails.append("the process")
    # A CANDIDATE'S PASS IS ON ITS STARTER'S LEASH: a real fill() whose pass never ends (its worker held), its supervisor a process the rig kills - it ends
    fill_s = ("import time, refresh, paths\n"
              "refresh._worker = lambda: time.sleep(10 ** 6)\n"
              "refresh.stands = lambda: {'stands': False, 'why': 'the rig', 'world': 'the rig', 'read': None}\n"
              "paths.new_locations = lambda: {}\n"
              "refresh.fill()\n")
    sup_f = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    pf_ = subprocess.Popen([sys.executable, "-c", fill_s], stdout=subprocess.PIPE, cwd=str(HERE), text=True, env=dict(_os.environ, ORCHARD_STATE=str(td), ORCHARD_SUP_PID=procs_.said(procs_.of(sup_f.pid))))
    began = pf_.stdout.readline().strip()
    sup_f.kill()
    try:
        gone_f = pf_.wait(timeout=20)
    except subprocess.TimeoutExpired:
        pf_.kill()
        gone_f = None
    said_f = (pf_.stdout.read() or "").strip()
    ok = began.startswith("making the world this code reads") and gone_f == 0 and "supervisor gone" in said_f
    print(("PASS  " if ok else "FAIL  ") + "A CANDIDATE'S PASS IS ON ITS STARTER'S LEASH, READ BACK FROM A REAL PROCESS: a fill() whose pass never ends, its supervisor killed - it ends, saying so",
          (began, gone_f, said_f[-300:]) if not ok else "")
    if not ok:
        fails.append("the pass's leash")
    # A STAGE RUNS WHERE ITS PROCESS HOLDS WHAT IT WRITES: a real pass in a process the supervisor named no grant, on a hand data root - it writes
    # none of the world's locations there (the market's reply, the sync, the build are not its to write) and says so once; its status is its own state's
    hand = Path(scratch.folder(prefix="orchard-refresh-none-"))
    bare = {k_: v_ for k_, v_ in settings.without(_os.environ).items() if not k_.startswith("ORCHARD_")}
    r_none = subprocess.run([sys.executable, str(HERE / "refresh.py")], cwd=str(HERE), capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=300,
                            env=dict(bare, ORCHARD_LOCAL=str(hand / "local"), ORCHARD_STATE=str(hand / "state"), ORCHARD_COMPUTER=str(hand / "computer"), ORCHARD_DATA=str(hand / "data")))
    wrote = sorted(str(p_.relative_to(hand)) for p_ in hand.rglob("*") if not str(p_.relative_to(hand)).startswith(("state", "computer")))
    said_ = [ln for ln in (r_none.stdout or "").splitlines() if "not this process's to write" in ln]
    ok = r_none.returncode == 0 and not wrote and len(said_) >= 2 and any("the sync" in ln for ln in said_) and any("the market's reply" in ln for ln in said_) \
        and (hand / "state" / "data_status.json").exists()
    print(("PASS  " if ok else "FAIL  ") + "A STAGE RUNS WHERE ITS PROCESS HOLDS WHAT IT WRITES, READ BACK FROM A REAL PROCESS: a pass in a process that holds no grant, on a hand data root, "
          "writes none of the world's locations (the market's reply and the sync are the other writer's, said once each), and its status is its own state's",
          "" if ok else (r_none.returncode, wrote[:8], said_, (r_none.stdout or "")[-400:], (r_none.stderr or "")[-400:]))
    if not ok:
        fails.append("a stage by what the process holds")
    # EACH CODE SAYS ITS LOCATIONS AND WHETHER ITS WORLD STANDS, ITS WORLD KEYED BY WHAT MADE IT: on one data root this checkout and a fresh copy of it
    # (its files dated now, its curated text checked out with the other line endings: the same builder) name every location the same; the copy with
    # other confirmed corrections (another builder) names every location the same but the world - its own folder under the root of every world.
    # This code's world, on a root where nothing stands, does not stand, in the build rule's words
    import shutil as _sh
    import world as _wo
    fresh = hand / "fresh"
    for d_ in ("app", "library"):
        _sh.copytree(ROOT / d_, fresh / d_, ignore=_sh.ignore_patterns("__pycache__"))
    cf = fresh / "library" / "data" / "corrections.json"
    raw_c = cf.read_bytes()
    cf.write_bytes(raw_c.replace(b"\r\n", b"\n") if b"\r\n" in raw_c else raw_c.replace(b"\n", b"\r\n"))   # the same text, the other line endings
    on = dict(bare, ORCHARD_LOCAL=str(hand / "local"), ORCHARD_STATE=str(hand / "state"), ORCHARD_DATA=str(hand / "data"))
    said_at = lambda c_: _json.loads(subprocess.run([sys.executable, str(c_ / "library" / "paths.py"), "--locations"], capture_output=True, text=True, timeout=120, env=on).stdout or "{}")
    named = [said_at(ROOT), said_at(fresh)]
    r_st = subprocess.run([sys.executable, str(HERE / "refresh.py"), "--stands"], cwd=str(HERE), capture_output=True, text=True, timeout=300, env=on)
    st_ = _json.loads((r_st.stdout or "").strip().splitlines()[-1]) if (r_st.stdout or "").strip() else {}
    differ = lambda a_, b_: sorted(k_ for k_ in set(a_) | set(b_) if a_.get(k_) != b_.get(k_))
    roots_ = (hand / "local" / paths.WORLDS.relative_to(paths.LOCAL)).resolve()
    ok = named[0] and differ(named[0], named[1]) == [] and named[0]["world"][1:] == ["world", "laid"] and named[0]["cache"][1:] == ["world", "said"] \
        and Path(named[0]["world"][0]).parent.resolve() == roots_ and Path(named[0]["world"][0]).name == _wo.location().name and paths.locations()["world"][0] == _wo.location() \
        and st_.get("stands") is False and st_.get("why") == "facts: no facts yet" and Path(st_.get("world", "")) == Path(named[0]["world"][0])
    was_stale = globals()["dataset_stale"]
    try:
        globals()["dataset_stale"] = lambda: None
        cur_ = stands()
        globals()["dataset_stale"] = lambda: (_ for _ in ()).throw(OSError("the facts file is locked (rigged)"))
        bad_ = stands()
    finally:
        globals()["dataset_stale"] = was_stale
    ok = ok and cur_["stands"] is True and cur_["why"] is None and bad_["stands"] is False and "could not be read: OSError: the facts file is locked" in bad_["why"]
    print(("PASS  " if ok else "FAIL  ") + "EACH CODE SAYS ITS LOCATIONS AND WHETHER ITS WORLD STANDS, READ BACK FROM REAL PROCESSES: two checkouts of one builder on one data root, one with "
          "the other line endings, name every location the same, the world under the root of every world by the builder's id (paths' word the owner's); where nothing stands this "
          "code's world does not stand, in the build rule's words; a current one stands; one that cannot be read does not, in its error",
          "" if ok else (differ(named[0], named[1]) if named[0] else None, named[0].get("world"), named[1].get("world"), str(_wo.location()), st_, (r_st.stderr or "")[-300:], cur_, bad_))
    if not ok:
        fails.append("each code says its locations")
    # WHAT IS IN GIT IS THE CODE, AND A WORLD IS KEYED BY WHAT MADE IT: the fresh checkout (its files dated now) on a hand world whose facts this code
    # built says its facts stand (it reaches the matrix) - never a file's time of the checkout; the same checkout with other confirmed corrections is
    # another builder: it names every location the same but the world, its own folder, where nothing stands yet - it never reads this code's world
    wf = Path(named[0]["world"][0]) / "facts.json"                     # this code's world on the hand root, as its own process named it
    wf.parent.mkdir(parents=True, exist_ok=True)
    wf.write_text(_json.dumps({"built": "2026-01-02T00:00:00", "code": _wo._facts_code(), "securities": [], "span": [0, 1]}), encoding="utf-8")
    _os.utime(wf, (1000.0, 1000.0))

    def fresh_stands():
        r_ = subprocess.run([sys.executable, str(fresh / "app" / "refresh.py"), "--stands"], cwd=str(fresh / "app"), capture_output=True, text=True, timeout=300, env=on)
        return _json.loads((r_.stdout or "").strip().splitlines()[-1]) if (r_.stdout or "").strip() else {"why": (r_.stderr or "")[-300:]}
    same_ = fresh_stands()
    cf.write_bytes(cf.read_bytes() + b"\n")
    named.append(said_at(fresh))
    other_ = fresh_stands()
    ok = (same_.get("why") or "").startswith("matrix:") and Path(same_.get("world", "")) == wf.parent \
        and differ(named[0], named[2]) == ["world"] and Path(named[2]["world"][0]).parent.resolve() == roots_ \
        and other_.get("why") == "facts: no facts yet" and Path(other_.get("world", "")) == Path(named[2]["world"][0])
    print(("PASS  " if ok else "FAIL  ") + "WHAT IS IN GIT IS THE CODE, AND A WORLD IS KEYED BY WHAT MADE IT, READ BACK FROM REAL PROCESSES: a fresh checkout of this code, its files dated now, "
          "on a hand world whose facts this code built, says its facts stand; the same checkout with other confirmed corrections names every location the same but the world - "
          "a folder of its own under the root of every world, where no facts are yet", "" if ok else (same_, other_, named[0].get("world"), named[2].get("world")))
    if not ok:
        fails.append("what is in git is the code")
    # A CANDIDATE'S WORLD STANDS ONLY WITH EVERY CUBE THE ANSWERING WORLD HOLDS LAID HERE (answering_cubes): its readers will read them; a name
    # the store lacks is said, never a reason; a world that answers has no other world to hold; unknown locations are no standing; the asks follow
    import world as world_c
    real_c = (paths.answering_location, paths.why_unknown, world_c.held_cubes, world_c.cube_laid, world_c.read_now, globals()["dataset_stale"], globals()["_fetch_wants"])
    port_c = _os.environ.pop("ORCHARD_ANSWERING_PORT", None)
    z_c = XT.size_named(4, "hour")                                 # a size the answering world holds a cube at
    laid_c = {z_c: {"unlaid": "not laid yet", "names": 0, "lacking": 0}}
    got_c = {}
    try:
        globals()["dataset_stale"], world_c.read_now = (lambda: None), (lambda root=None: {"rig": 1})
        world_c.held_cubes = lambda folder: [z_c] if str(folder).endswith("their-world") else []
        world_c.cube_laid = lambda z: dict(laid_c[z])
        paths.why_unknown = lambda: "port 1: HTTP 503"
        globals()["_fetch_wants"] = lambda: {"cubes": {}, "files": []}
        paths.answering_location = lambda n: Path("their-world")
        got_c["answers"] = stands()                                # no answering release named beside it: the machine's own world
        _w.pop("wants", None)
        got_c["answers asks"] = dict(_asked_cubes(lambda line: None)[0])
        _os.environ["ORCHARD_ANSWERING_PORT"] = "1"
        paths.answering_location = lambda n: world_c.location()
        got_c["same"] = stands()                                   # the release named reads this same world: it answers
        paths.answering_location = lambda n: Path("their-world")
        got_c["unlaid"] = stands()
        _w.pop("wants", None)
        got_c["candidate asks"] = dict(_asked_cubes(lambda line: None)[0])
        laid_c[z_c] = {"unlaid": None, "names": 3, "lacking": 1}
        got_c["laid"] = stands()
        paths.answering_location = lambda n: None
        got_c["unknown"] = stands()
    finally:
        (paths.answering_location, paths.why_unknown, world_c.held_cubes, world_c.cube_laid, world_c.read_now, globals()["dataset_stale"], globals()["_fetch_wants"]) = real_c
        _w.pop("wants", None)
        _os.environ.pop("ORCHARD_ANSWERING_PORT", None)
        if port_c is not None:
            _os.environ["ORCHARD_ANSWERING_PORT"] = port_c
    ok_c = (got_c["answers"]["stands"] and got_c["answers"]["cubes"] == {} and got_c["answers asks"] == {} and got_c["same"]["stands"] and got_c["same"]["cubes"] == {}
            and not got_c["unlaid"]["stands"] and got_c["unlaid"]["why"] == "cubes: the universes' cube at %s: not laid yet" % z_c
            and list(got_c["candidate asks"]) == [z_c] and "held by the answering world" in got_c["candidate asks"][z_c]
            and got_c["laid"]["stands"] and got_c["laid"]["cubes"] == {z_c: {"names": 3, "lacking": 1}}
            and not got_c["unknown"]["stands"] and "did not say its locations (port 1: HTTP 503)" in got_c["unknown"]["why"])
    print(("PASS  " if ok_c else "FAIL  ") + "A CANDIDATE'S WORLD STANDS ONLY WITH EVERY CUBE THE ANSWERING WORLD HOLDS LAID HERE: its pass asks them; not laid, it does not stand, "
          "naming the size; laid whole with a name the store lacks, it stands and says the count; a world that answers holds no other's; unknown locations are no standing",
          "" if ok_c else got_c)
    if not ok_c:
        fails.append("a candidate's cubes")
    runs_was = globals()["runs"]                                    # THE BOOKS' LINE IS DERIVED FROM runs(): whose work, never a time
    try:
        said_b = []
        for r_b in (True, False):
            globals()["runs"] = lambda stage, r_b=r_b: r_b
            said_b.append(_books_said())
    finally:
        globals()["runs"] = runs_was
    if not (said_b[0].startswith("this pass's") and said_b[1].startswith("not this pass's") and not any(ch.isdigit() for ch in "".join(said_b))):
        fails.append("the books' line: %s" % said_b)
    list_now = list_held()
    print(("PASS  " if list_now == list_was else "FAIL  ") + "THE RIG LEFT THE MACHINE'S S&P LIST UNTOUCHED: the default folder of the public tables' replies (paths.INDEX_LIST) holds after the rig what it held before it",
          "" if list_now == list_was else ("came: %s, went: %s" % (sorted(set(list_now) - set(list_was)), sorted(set(list_was) - set(list_now)))))
    if list_now != list_was:
        fails.append("the machine's S&P list")
    print(("PASS  " if not reached_market else "FAIL  ") + "THE RIG RAN NO REAL ROUND: from its first pass to its last line the market's reply was never asked for in earnest, the feed's thread that its passes start asking by hand",
          "" if not reached_market else reached_market[:3])
    if reached_market:
        fails.append("a real round of the feed")
    now_held = held_whole(started_on)
    untouched = now_held == left
    print(("PASS  " if untouched else "FAIL  ") + "THE RIG LEFT THE STATE IT WAS STARTED ON UNTOUCHED: every file of that folder (its path, size and moment written) is as it was at the rig's first line - the gate's rigs share one state, and a file left there is read by the next",
          "" if untouched else "came or changed: %s; went: %s" % (sorted(set(now_held) - set(left))[:10], sorted(set(left) - set(now_held))[:10]))
    if not untouched:
        fails.append("the state it was started on")
    print("refresh status selftest:", "PASS" if not fails else "FAIL: " + " | ".join(fails))
    return not fails


if __name__ == "__main__":
    if "--selftest" in sys.argv:                                # the rig, in a process on a machine of its own (--here: that process)
        sys.exit((0 if _selftest() else 1) if "--here" in sys.argv else _on_a_hand_machine())
    if "--fill" in sys.argv:                                    # the world this code reads made to stand by its own pass (fill)
        sys.exit(0 if fill() else 1)
    if "--stands" in sys.argv:                                  # whether the world this code reads stands current: a read (stands)
        print(_json.dumps(stands()))
        sys.exit(0)
    if "--status" in sys.argv:
        print(_json.dumps(status(), indent=1))
        sys.exit(0)
    if "--process" in sys.argv:
        _process()
    _worker()                                                   # the CLI: one pass here, its output complete when it ends
    print(_json.dumps(status(), indent=1))
