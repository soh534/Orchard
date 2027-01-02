"""Local server that auto-syncs the market-explorer data on every page load.

Open via launch.bat (or run `python app/serve.py --reload --open`; every start names its mode, MODES below). Each load/refresh of
http://localhost:8765 kicks refresh.main() FIRST — non-blocking: it starts the data
worker if none runs and writes the derived status — then serves index.html; the page fetches everything it shows from this server's
endpoints (/members, /candles, /derive, /backtest ...) over .local/derived/dataset.bin, which the
data worker keeps current (refresh.py: ingest.sync -> build -> audit, in the background).
This is what makes opening OR hitting F5 always show current data; a plain
file:// page can't run Python.
"""

import collections
import contextlib
import http.server
import itertools
import json
import math
import os
import re
import select
import socket
import ssl
import sys
import threading
import time
import webbrowser
from functools import partial
from pathlib import Path
from threading import Lock, Thread, Timer, active_count

if "--verify" in sys.argv and not os.environ.get("ORCHARD_BOOKS"):   # A VERIFY INSTANCE'S BOOKS ARE ITS OWN (2026-11-10: the books run on live alone), while the saved strategies, mixes, lines and watchlist are the one list it shares with live (paths.DATA_HOME); a proving instance's are named already (proving.prepare). Set before the first import that reads paths: refresh does, and paths reads the environment once
    os.environ["ORCHARD_BOOKS"] = str(Path(os.environ.get("ORCHARD_STATE") or (Path(__file__).resolve().parent.parent / ".local" / "verify")) / "books_defs")


import refresh   # same directory

for _stream in (sys.stdout, sys.stderr):                 # a log line must never fail the server or a build: under a redirected stdout (a scheduled task, a service, a file) Windows picks cp1252, and one '∪' in a build message raised UnicodeEncodeError
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "library"))   # THE one hop: app -> library. app may import library; library may never import app.
import env                                               # before any native library: OpenBLAS reads its thread count as it loads (env.py)
if os.environ.get("ORCHARD_LOG"):                        # A SERVER OUTLIVES THE SUPERVISOR'S RESTART (2026-11-05): nothing stands between it and its log, for a child too
    import fileio as _fileio
    sys.stdout = sys.stderr = _fileio.LineLog(os.environ["ORCHARD_LOG"])
import procs                                          # noqa: E402  (library/procs.py: the machine's process facts)
import settings                                       # noqa: E402  (library/settings.py: the address this server answers on, APP_ADDRESS, among the machine's settings)
import modes as _modes                                # noqa: E402  (library/modes.py: the one reading of what a program is asked to do)
import fileio                                         # noqa: E402  (library/fileio.py: whole-file writes, and the reads of files other processes replace)
import exchange_time as XT                         # every exchange-time fact
import said as _said                               # A REFUSAL INSIDE A REPLY: its one form (library/said.py)
import asking                                      # whether an ask may go on to ask for what is not held (library/asking.py): this computer's may, a device's may not
import sign_in                                     # HOW ANOTHER DEVICE IS KNOWN (library/sign_in.py): the password, its sessions, the certificate
import asker                                       # WHO ASKS (library/asker.py): every request passes its door before any route, and only this computer's own pass
import supervisor_doing as _sd                     # AN INSTANCE THAT YIELDS TO THE SUPERVISOR'S RUNS (a research bench): its environment read once, here; every other instance never reads the supervisor
import kept                                        # THE KEPT LAYER IS THE PROCESS'S FROM ITS LOAD: every reply names how many runs the process made (kept.MADE), and a module read while another thread imports it is half made - every reply in a new child's first moments answered 500
_VERIFY = "--verify" in sys.argv                    # THE VERIFY INSTANCE (2026-09-26): the same code with its own state (.local/verify unless ORCHARD_STATE says otherwise),
if _VERIFY:                                         # the sim standing in for every IBKR book, no data worker - the suites' target in the supervisor's gate
    os.environ.setdefault("ORCHARD_STATE", str(HERE.parent / ".local" / "verify"))   # paths.verify_state's rule
PORT = int(next((a for a in sys.argv[1:] if a.isdigit()), None) or os.environ.get("PORT") or 8765)   # port from argv (launch.json) > PORT env > default 8765
import strategy as _strategy                       # THE MAKINGS' ONE COUNT (strategy.making_procs), read by the pool at every ask it places - loaded with the process, never half made under an ask


def _making_pids():
    """The pids making a strategy's run on the machine now (the makings' one count): the pool gives their members no other work (_Pool.take)."""
    return _strategy.making_procs()


def _tree_scores(path):
    """/gderive over the TREE's territories (kind tree|own) is a WORLD-FAMILY request (2026-09-06): it needs the world tree, and
    the family that builds trees is the only one allowed to build them - measured with the browser's request timings, the
    compute child was building the map's tree itself, twice (one thread per metric), while the tree request waited behind the
    scores and then found their file. A sector score needs no tree and stays with the compute child."""
    if not path.startswith("/gderive"):
        return False
    from urllib.parse import urlparse, parse_qs
    return (parse_qs(urlparse(path).query).get("kind") or ["sector"])[0] in ("tree", "own")


def _family(path, *names):
    """A ROUTE IS A NAME (2026-11-03): a path belongs to a family by its name - the path before the query - never by a prefix (the
    engine's /book had taken the worker's /books, /books/new and /books/cmd with it: the Books pane got "not a rule spec: ''")."""
    return path.split("?", 1)[0] in names


CHILDREN = (   # THE COMPUTE FAMILIES, ONE TABLE (2026-10-31; their processes a pool since 2026-11-07, _Pool): each family's asks served by processes of its own beside the serving worker; a request goes to the family that takes it, the rest stay with the worker (the page, its ticks, the status)
    ("clustering", lambda p: _family(p, "/derive", "/ranking", "/setups") or (_family(p, "/gderive") and not _tree_scores(p))),   # 2026-08-27: one lock cannot serve a chart's 6 ms fetch and a whole-universe build (6 ms -> 320 ms behind ONE derive); /gderive joined 2026-08-30 (a fresh clustering is seconds of Python: on the worker it overflowed the accept backlog)
    ("world", lambda p: _family(p, "/world", "/wderive", "/lineages") or _tree_scores(p)),   # 2026-09-02: a world-tree build is ~15 s of Python, a burst of them starved a 2.5 s clustering ask into 143 s; every consumer of a world tree lives here (2026-09-06: the tree's territory scores)
    ("engine", lambda p: _family(p, "/backtest", "/book")),   # /book (2026-11-03): a universe strategy's book, made and kept here - a chart's child asks for it instead of computing it under its own lock   # 2026-10-29: a run of the engine over many candles is minutes of Python - in the worker it starved every chart ask beside it
    ("candles", lambda p: _family(p, "/candles", "/gains", "/indicators", "/profile")),   # THE CANDLE FAMILY (2026-10-31, piece E): in the worker under one lock beside the page's ticks, 82 asks at once waited 3-24 s each for 0.3 s of work apiece
)
_NOT_THE_WORK = ("job", "b", "sb", "a", "t0", "t1", "prev", "mixv", "view")   # an ask's moment, its own names and the shape of its reply: the same work asked at another moment, or drawn as another view of it (a strategy's pane and its chart read one run), goes where that work's memory is (_work_key)


def _work_key(path):
    """THE WORK AN ASK ASKS FOR (2026-11-07, the pool): its route and its query, less its moment and its own names."""
    from urllib.parse import urlsplit, parse_qsl
    u = urlsplit(path)
    return u.path + "?" + "&".join(sorted("%s=%s" % kv for kv in parse_qsl(u.query, keep_blank_values=True) if kv[0] not in _NOT_THE_WORK))


ASK_VALUE_SHOWN = 48                               # a parameter's value longer than this is shown in a record by its head and the digest of the whole value (ask_named)


def _digest(text):
    """A short digest of a text: two texts that differ never share it in practice (12 hex digits)."""
    import hashlib
    return hashlib.blake2b(text.encode("utf-8"), digest_size=6).hexdigest()


def ask_named(path):
    """AN ASK NAMED WHOLE IN EVERY RECORD (2026-12-16, the asks record: a cut at 200 characters fell inside a rule's packed text and five
    different asks were read as one ask computed three times): {route, job, ask: the digest of the whole path, work: the digest of the work
    it asks for (_work_key: the same work at another moment or job shares it), path: the path for a person - every parameter in its place,
    a value longer than ASK_VALUE_SHOWN shown by its head and its own digest, never the url's tail cut off - shortened: the parameters whose
    value in `path` is not whole}. Every record that names an ask - logs/asks.jsonl, the [ask] lines, /asks, slo.jsonl's slowest - names it here."""
    from urllib.parse import urlsplit, parse_qsl
    u = urlsplit(path)
    shown, shortened = [], []
    for part in (u.query.split("&") if u.query else []):
        k, eq, v = part.partition("=")
        if len(v) > ASK_VALUE_SHOWN:
            v = "%s...#%s" % (v[:12], _digest(v))
            shortened.append(k)
        shown.append(k + eq + v)
    job = dict(parse_qsl(u.query, keep_blank_values=True)).get("job")
    return {"route": u.path, "job": job, "ask": _digest(path), "work": _digest(_work_key(path)),
            "path": u.path + ("?" + "&".join(shown) if u.query else ""), "shortened": shortened}


SECURITY_ASKS = ("ticker", "tickers", "names", "ids", "benchmark", "of_name", "chart")   # THE ASK'S PARAMETERS A HANDLER READS AS SECURITIES, each a name or a list of them (a,b): said once, here
ASKS_OF_ASKS = ("series",)                         # a parameter whose pieces (;) are asks of their own (a series' ticker=, res=, ...)


def owned_ask(path):
    """THE ASK'S DOOR: every value an ask names a security by (SECURITY_ASKS, and the same in each piece of an ask of asks) under its
    record's id (dataset_query.own_name), before any handler reads it - so no reader below holds a name kept outside the world (the page's
    memory, the saved lists, a typed address) that is not a record's id. Every other value passes as sent: a saved thing's name, a book's,
    a command - whatever it holds; a line (spec=, col=, s=) is the language's and is read through its own door (indicators.resolve). An
    ask naming no id is itself, the world not asked."""
    from urllib.parse import urlsplit
    u = urlsplit(path)
    if "@" not in u.query and "%40" not in u.query.upper():
        return path
    q = _owned_query(u.query)
    return path if q is None else u.path + "?" + q


def own_reply(path):
    """/own?kept=a,b: each name the page's kept view holds at a security's place, under its record's id (dataset_query.own_name)."""
    from urllib.parse import urlparse, parse_qs
    import dataset_query as dq
    kept = [x for x in ((parse_qs(urlparse(path).query).get("kept") or [""])[0]).split(",") if x]
    return {"owned": {x: dq.own_name(x) for x in kept}}


def _owned_query(query):
    """A query with its securities under their records' ids (owned_ask), or None when it names none that moves."""
    from urllib.parse import parse_qsl, urlencode, quote
    import dataset_query as dq
    pairs, moved = parse_qsl(query, keep_blank_values=True), False
    out = []
    for k, v in pairs:
        if k in SECURITY_ASKS:
            w = ",".join(dq.own_name(x) for x in v.split(","))
        elif k in ASKS_OF_ASKS:
            w = ";".join(p if p_ is None else p_ for p in v.split(";") for p_ in (_owned_query(p),))
        else:
            w = v
        moved = moved or w != v
        out.append((k, w))
    return urlencode(out, quote_via=quote, safe=",~/:@") if moved else None


class _Pool:
    """THE COMPUTE PROCESSES (2026-11-07: the user's asks waited on each other inside one interpreter per family - the minute's two
    colour derives about 3 s each where alone they take 1.6 to 2.0 s, a reload's burst 4 to 5.6 s): each family's asks are served by processes of
    its own, each its own interpreter. An ask goes to the process that last served the same work while that one serves nothing else (its memory
    is warm there, and one work is never built twice at once), else to an idle one, else to the one that last served it; when no idle process is
    left one more is started, so a spare stands ready and no ask waits for a start - never more than the machine runs at once (its logical
    cores). The worker alone holds it, and knows where each forwarded job runs: a cancel or a progress poll goes there alone. What a burst started
    goes once the burst is over: a member idle for RETIRE_S beyond the KEEP each family keeps is stopped, the longest idle first (each holds memory
    of its own - on live 0.3 to 1.75 GB a process, 2026-11-09)."""
    KEEP = 2                                       # a family's standing members: one to work, one ready
    RETIRE_S = 600                                 # how long a member beyond them stands idle before it is stopped

    def __init__(self, spawn, cap):
        self._lock = Lock()
        self._spawn, self._cap = spawn, cap        # spawn(family) -> (port, process), a member started
        self._members = {}                         # family -> [[port, process or None, ready, {work: asks in flight}, idle since (monotonic) or None while it serves, its interpreter's pid once ready]]
        self._home = {}                            # (family, work) -> the port that last served it
        self._jobs = {}                            # job -> the port its ask runs on
        self.making = _making_pids                 # () -> the pids making a strategy's run on the machine now (the makings' one count, strategy.making_procs)

    def add(self, family, port, proc=None, ready=False, pid=None):
        with self._lock:
            self._members.setdefault(family, []).append([port, proc, ready, {}, time.monotonic(), pid])

    def start(self, family):
        port, proc = self._spawn(family)
        self.add(family, port, proc)
        Thread(target=self._until_ready, args=(port, proc), name="a member's start", daemon=True).start()
        return port

    def _until_ready(self, port, proc):
        import urllib.request
        while proc is None or proc.poll() is None:
            try:
                with urllib.request.urlopen("http://127.0.0.1:%d/ping" % port, timeout=2) as r:
                    r.read()
                    pid = int(r.headers["X-Orchard-Pid"])
                with self._lock:
                    for ms in self._members.values():
                        for m in ms:
                            if m[0] == port:
                                m[2] = True
                                m[5] = pid
                return
            except Exception:
                time.sleep(0.2)

    @staticmethod
    def _alive(m):
        return m[1] is None or m[1].poll() is None

    def take(self, family, work, job=None):
        """The port an ask of `family` doing `work` is served on, counted in flight until give(). A MAKING DOES NOT SHARE ITS PROCESS WITH THE
        USER'S OTHER ASKS: a member making a strategy's run (the machine's one count says its pid) is given no other work - only an ask of the very work
        it serves, which waits for that same run - and is not counted against the cap; when every member is making, one more is started at once
        and the ask goes to it."""
        grow = False
        making = self.making()
        with self._lock:
            ms = self._members[family] = [m for m in self._members.get(family, []) if self._alive(m)]
            free = [m for m in ms if m[5] not in making]
            ready = [m for m in free if m[2]]
            home = next((m for m in ms if m[2] and m[0] == self._home.get((family, work))), None)
            if home is not None and home[5] in making:
                pick = home if work in home[3] else None
                home = None
            else:
                pick = home if home is not None and set(home[3]) <= {work} else None
            if pick is None:
                pick = next((m for m in ready if not m[3]), None)
            if pick is None:
                pick = home or min(ready or free, key=lambda m: sum(m[3].values()), default=None)
            if pick is not None:
                pick[3][work] = pick[3].get(work, 0) + 1
                pick[4] = None
                self._home[(family, work)] = pick[0]
                if job:
                    self._jobs[job] = pick[0]
                grow = not any(not m[3] for m in free) and sum(1 for v in self._members.values() for m in v if m[5] not in making) < self._cap
        if pick is None:
            if not ms:
                raise RuntimeError("no process of the %s family is running" % family)
            self.start(family)                         # every member making a run: one more, now - the ask goes to it as it starts (_proxy's door is tried again until it binds)
            return self.take(family, work, job)
        if grow:
            Thread(target=self.start, args=(family,), name="a member's start", daemon=True).start()
        return pick[0]

    def give(self, port, family, work, job=None):
        with self._lock:
            for m in self._members.get(family, []):
                if m[0] == port and work in m[3]:
                    m[3][work] -= 1
                    if not m[3][work]:
                        del m[3][work]
                    if not m[3]:
                        m[4] = time.monotonic()
            if job and self._jobs.get(job) == port:
                del self._jobs[job]

    def retire(self, now=None):
        """Stops the members idle for RETIRE_S beyond the KEEP of their family, the longest idle first; their ports, in the order stopped. A member
        leaves the pool under the lock, so no ask is sent to it after; it serves nothing then, by construction."""
        now = time.monotonic() if now is None else now
        gone = []
        with self._lock:
            for family, ms in self._members.items():
                alive = [m for m in ms if self._alive(m)]
                idle = sorted((m for m in alive if m[2] and not m[3] and m[4] is not None and now - m[4] >= self.RETIRE_S), key=lambda m: m[4])
                for m in idle[:max(0, len(alive) - self.KEEP)]:
                    ms.remove(m)
                    gone.append(m)
            ports = {m[0] for m in gone}
            for k in [k for k, port in self._home.items() if port in ports]:
                del self._home[k]
        for m in gone:
            if m[1] is not None:
                procs.kill_tree(procs.of(m[1].pid))
        return [m[0] for m in gone]

    def retiring(self):
        """The worker's thread: retire() each tenth of RETIRE_S."""
        while True:
            time.sleep(self.RETIRE_S / 10)
            self.retire()

    def port_of(self, job):
        with self._lock:
            return self._jobs.get(job)

    def ports(self):
        """[(family, port)] of every member alive."""
        with self._lock:
            return [(f, m[0]) for f, ms in self._members.items() for m in ms if self._alive(m)]


_POOL = None           # the worker's compute processes (_Pool), made in _serve(); None inside a member (it answers its family itself) and under --compute-off
_refresh_lock = Lock()   # serialize: concurrent page loads must not refetch in parallel
from memo import Memo, Replies                # A VALUE KEPT IN MEMORY; A KEPT REPLY IS AN ANSWER (Replies: a whole reply is kept only when it holds no refusal) (2026-10-31): the request threads share what is kept between requests
def _machine(headers):
    """WHOSE ASK THIS IS, from its headers: the machine's when its asker marked it so (landing, refresh, the sessions' pages - app/machine_page.py -
    and this server's own children), the user's otherwise. The one reading of it: the user's record, the user's wait, and who made a saved strategy all ask here."""
    return bool(headers.get(asker.MACHINE))


def _saved_list():
    """WHAT /saved SERVES, and the reply to a save and a delete: {"strategies": {name: recipe} as the store holds them, in name order, "machine": [the
    names the machine made], "name_most": the most characters a name holds} - every reader of the recipes reads them as before; who made each is the
    store's own fact (which file holds it), and so is how long a name may be (saved_strategies.NAME_MOST), said at the name box."""
    import saved_strategies as _ss
    return dict(_ss.listing(), name_most=_ss.NAME_MOST)


def _said_of(e):
    """AN EXCEPTION IN WORDS (2026-11-03: 'ValueError: ...' was shown on the pane and inside a menu): a ValueError is the code refusing in its own words, and those are what is said; anything else is a failure, named by its class."""
    import dataset_query as _dq
    return str(e) if isinstance(e, (ValueError, _dq.NoSuchSecurity, Passing)) or getattr(e, "waits_on_person", False) is True else f"{type(e).__name__}: {e}"   # a failure that waits on a person was written for that person


class Passing(Exception):
    """A REPLY OF THE MOMENT THE SERVER ITSELF SAYS (a bench waiting on the supervisor's run, no world on disk yet, the compute child unreachable): its
    words are the server's own sentence, and it passes - asked again (transient). waits_on_person: what it waits on is a person's to mend (the
    failure it carries was born so), though it is asked again all the same."""
    transient = True

    def __init__(self, words, waits_on_person=False):
        super().__init__(words)
        self.waits_on_person = waits_on_person


def _failure(e):
    """AN ASK'S ERROR AS THE PAGE READS IT: its words (_said_of) and, when the exception was born of the moment rather than of what was asked (its
    class says so: transient - a lock another process held past its wait), transient, which the page asks again; any other error is the answer
    to its ask, whatever its status, and stands at the pane until the ask changes. WHO MENDS IT, as it was born: person, when it waits on a
    person (a setting Missing or Bad, settings.py; a reply of the moment that carries one, _no_dataset) - the page then says it waits on the person at it,
    never that nothing needs to be done. THE WORLD'S ABSENCE (world.NoWorldYet, whichever route met it) while its making waits on a person
    (refresh.waits_on_person, asked now) is that person's step, in the settings' own sentence alone - as _no_dataset says it."""
    import world as _w_x
    why = refresh.waits_on_person() if isinstance(e, _w_x.NoWorldYet) else None
    if why is not None:
        return {"error": why, "transient": True, "person": True}
    out = {"error": _said_of(e)}
    if getattr(e, "transient", False) is True:
        out["transient"] = True
    if getattr(e, "waits_on_person", False) is True:
        out["person"] = True
    return out


from derivations import MAKING_WAITS         # THE WAITS THAT ARE A RUN BEING MADE (library/derivations.py): an ask's seconds in them are what the page says at the pane, and are not counted against the standard
from landing import ASK_STANDARD_S            # THE STANDARD (2026-11-04): any operation answers within about this; an ask past it says OVER in the log
SLOW_ASK_S = 2.0                               # an ask this long says its own time in the log (Handler.handle_one_request)
_ASKS = {}                                     # thread id -> the ask it is serving in this process: what /asks shows, what an ask's log line says ran beside it
_ASKS_DONE = collections.deque(maxlen=64)      # the last asks ended in this process: their time, and how long a cancelled one took to stop
_SPANS = collections.deque(maxlen=512)         # the asks ended in this process lately: (start, end, forwarded, path) - what the asks that ran beside one are read from (_beside)
_ASKS_LOG_LOCK = Lock()                        # one line at a time into logs/asks.jsonl (_ask_record)


def _beside(t0, t1, me):
    """THE ASKS THAT RAN BESIDE AN ASK IN THIS PROCESS over [t0, t1] (epoch seconds; 2026-11-07, one interpreter per family: the next ask
    waited out a long one): (the time at least one of them ran - the union of their spans - and their paths, each once), of the other asks
    that hold this process's interpreter - one forwarded to a child waits on it and holds nothing here."""
    spans = [(s, e, p) for s, e, fwd, p in list(_SPANS) if not fwd and e > t0 and s < t1]
    spans += [(a["at"], t1, a["path"]) for tid, a in list(_ASKS.items()) if tid != me and not a.get("fwd") and a["at"] < t1]
    total, reach, who = 0.0, t0, []
    for s, e, p in sorted((max(s, t0), min(e, t1), p) for s, e, p in spans):
        if p not in who:
            who.append(p)
        if e > reach:
            total += e - max(s, reach)
            reach = e
    return total, who


def _ask_record(line):
    """EVERY ASK OF THE USER'S, AS IT WAS SERVED (2026-11-07: an hour of asks can be replayed to say what share of their time
    waited on another ask): one line of logs/asks.jsonl, a rolling log - when it began, what it asked, where it ran, its time split, the
    time another ask ran beside it, and the child's own split when it was forwarded."""
    import paths as _pt
    with _ASKS_LOG_LOCK:
        try:
            fileio.append_line(_pt.STATE / "logs" / "asks.jsonl", json.dumps(line))
        except OSError:
            pass


def from_others(line):
    """The seconds an ask of the record waited on another ask's work: its rest in the process that ran it while another ask ran beside
    it there, and the time it stood queued for one. Waiting for its own work (a build it needs, held under a named lock) is not."""
    c = line.get("child")
    if c:                                          # forwarded: the child's own split, the time it stood queued there too
        rest, beside, queued = c["wall"] - c["cpu"] - c["blocked"], c["beside"], line["queued"] + c["queued"]
    else:
        rest, beside, queued = line["wall"] - line["queued"] - line["cpu"] - sum(line["blocked"].values()), line["beside"], line["queued"]
    return min(max(0.0, rest), beside) + queued
_ASK_SEQ = itertools.count(1)
_SLO = {}                                      # (minute, the commit of the release that answered) -> [the user's asks, over the standard, the slowest, its path, {route: [asks, over, slowest]}]: the service level, read by the supervisor (slo.jsonl)
_SLO_LOCK = Lock()
_LIVES = {}                                    # a page life -> its browser, as its ring frames say (POST /ring?browser=&page=)
_OPENS_LOCK = Lock()


def _opens_file():
    import paths as _pt
    return _pt.STATE / "opens.json"


def _open_note(job, path):
    """THE USER'S PAGE OPENS, AS THE SERVER SAW THEM (2026-11-07: a release is not fit until it answers what the page asks when it
    opens - the page marks those asks X-Page-Open): each browser's newest open - its page life, when it began, the asks that showed the view it
    restored (their job left off) - kept in the instance's state across releases (opens.json), so the next release's warm asks them first. A
    page life is known from its own job (the page names each ask's job by its life: a prefix, the life, a count) and its browser from its ring
    frames; an ask whose life no frame has named yet is kept under its job's head until one does (_life_named)."""
    head = (job or "").rsplit("-", 1)[0]
    if not head:
        return
    life = next((l_ for l_ in sorted(_LIVES, key=len, reverse=True) if l_ and head.endswith(l_)), None)
    key, mark = (_LIVES[life], life) if life else ("life " + head, head)
    bare = re.sub(r"[?&]job=[^&]*", lambda m: "?" if m.group(0)[0] == "?" else "", path).replace("?&", "?")
    with _OPENS_LOCK:
        try:
            opens = fileio.read_json(_opens_file())
        except (OSError, ValueError):
            opens = {}
        o = opens.get(key)
        if o is None or o.get("life") != mark:
            o = opens[key] = {"life": mark, "at": round(time.time(), 3), "asks": []}
        if bare not in o["asks"]:
            o["asks"].append(bare)
            fileio.write_json(_opens_file(), opens)


def _life_named(browser, life):
    """A ring frame names a page life's browser: the asks kept under a job's head that ends with the life move to its browser, as its newest open."""
    if not browser or not life or _LIVES.get(life) == browser:
        return
    _LIVES[life] = browser
    with _OPENS_LOCK:
        try:
            opens = fileio.read_json(_opens_file())
        except (OSError, ValueError):
            return
        moved = [k for k in opens if k.startswith("life ") and k[5:].endswith(life)]
        if not moved:
            return
        o = {"life": life, "at": min(opens[k]["at"] for k in moved), "asks": []}
        for k in moved:
            o["asks"] += [p_ for p_ in opens.pop(k)["asks"] if p_ not in o["asks"]]
        opens[browser] = o
        fileio.write_json(_opens_file(), opens)


_RECENT = collections.deque(maxlen=4000)       # (when, the path) of what the page asked here: what a new version reads before it takes the port (landing.replay)
_RECENT_NOT = ("/ping", "/datastatus", "/progress", "/cancel", "/ring", "/asks", "/landing", "/proving", "/bye", "/life", "/sign-in", "/sign-out")   # the page's ticks and the machine's own: what the user looks at is everything else


class _NotHeard(Exception):
    """A hop answered by one that does not say it answered the asker it was asked for (asker.heard): a release older than that word. Its reply goes no further."""


def _hop(port, path, who, body=None, page=None, machine=False, sent=None, timeout=None):
    """ONE HOP: an ask of a request passed on to another process of this Orchard on this machine - a compute child, another release - for the
    asker `who` (asker.hop), a POST when it has a body; `sent`: the moment it was first sent, when this is another try
    of it. -> the reply, or raises what its opening raises (an HTTPError is the other's own reply), and _NotHeard when the reply was not given to
    `who`. Every ask this file makes for a request is made here, but a life's stream (_relay_life), which says and hears the same words on a
    socket of its own."""
    import urllib.request
    import urllib.error
    headers = dict(asker.hop(who, time.time() if sent is None else sent, machine), **({PAGE_HEADER: page} if page else {}))
    try:
        r = urllib.request.urlopen(urllib.request.Request("http://127.0.0.1:%d%s" % (port, path), data=body, method="GET" if body is None else "POST", headers=headers), timeout=timeout)
    except urllib.error.HTTPError as e:
        if not asker.heard(who, e.headers):
            e.close()
            raise _NotHeard("the process at %d answered without saying for whom" % port)
        raise
    if not asker.heard(who, r.headers):
        r.close()
        raise _NotHeard("the process at %d answered without saying for whom" % port)
    return r


def _client_gone(sock):
    """Has the other end closed this connection? (Readable with nothing to read is its end; a next request on it is not.) Over TLS what is there to
    read cannot be looked at without taking it (an SSLSocket refuses MSG_PEEK), and its end comes as a record of its own: a page says nothing more
    until its ask is answered, so anything to read while it is answered is the end."""
    try:
        ready, _w, _x = select.select([sock], [], [], 0)
        return bool(ready) and (isinstance(sock, ssl.SSLSocket) or sock.recv(1, socket.MSG_PEEK) == b"")
    except (OSError, ValueError):                  # ended here while being asked (a closed socket has no number)
        return True


class _Watch:
    """One forwarded ask's watch: the page's connection it came on, the child's port it runs at, its job, and who asks. The connection is kept and carries the
    next ask too, so what is watched is the ask: two asks on one connection are two watches."""

    def __init__(self, sock, port, job, who):
        self.sock, self.port, self.job, self.who = sock, port, job, who

    def fileno(self):                                 # select waits on the watch itself
        return self.sock.fileno()


class _Drops:
    """A CANCEL REACHES THE WORK (2026-11-04, the task system's law in the server): while a child works on an ask the worker's thread is
    blocked on the child and nobody reads the page's connection, so a page that dropped its ask left the child working for nobody (a pane's
    moment moved: dozens of whole passes; the machine's map, an ask's 366 s wall for 39 s of work). One thread here watches the connections
    of the asks being forwarded; one that closes cancels its job at the child, whose next checkpoint stops the work. A WATCH IS ONE ASK'S
    (2026-12-24): it is ended by itself alone (_Watch), so neither the thread's older look nor an earlier ask's end takes the watch of the
    next ask on the same connection."""

    def __init__(self):
        self.lock = Lock()
        self.watches = set()                          # the asks being forwarded now
        self.thread = None

    def watch(self, sock, port, job, who):
        """The ask's watch, begun: what forget ends."""
        w = _Watch(sock, port, job, who)
        with self.lock:
            self.watches.add(w)
            if self.thread is None:
                self.thread = Thread(target=self._run, name="dropped-asks", daemon=True)
                self.thread.start()
        return w

    def forget(self, w):
        with self.lock:
            self.watches.discard(w)

    def _run(self):
        while True:
            with self.lock:
                held = list(self.watches)
            if not held:
                time.sleep(0.05)
                continue
            try:
                ready, _w, bad = select.select(held, [], held, 0.05)
            except (OSError, ValueError):                 # a connection ended since the list was read: its ask forgets it at once
                time.sleep(0.01)
                continue
            for w in set(ready) | set(bad):
                gone = _client_gone(w.sock)
                with self.lock:
                    stood = w in self.watches             # its ask may have ended since the list was read
                    self.watches.discard(w)               # a next request on the connection (not an end): nothing more to watch either
                if gone and stood:
                    Thread(target=self._cancel, args=(w,), daemon=True).start()

    @staticmethod
    def _cancel(w):
        try:
            _hop(w.port, "/cancel?job=" + w.job, w.who, body=b"", timeout=2).read()   # a cancel is a write: POST (WRITES)
        except Exception as e:
            sys.stderr.write("%s [ask] the cancel of %s did not reach the child at %s: %s\n" % (time.strftime("%Y-%m-%d %H:%M:%S"), w.job, w.port, e))


_DROPS = _Drops()
ASK_STANDS_S = ASK_STANDARD_S                  # AN ASK PAST THE STANDARD SAYS WHERE IT STANDS (2026-11-10: the sector colour of 14.9 s at 00:00:58 ended before the first look, then at 15 s, and its cause could not be read), then at each doubling


def _ask_recorder():
    """THE ASK THAT TAKES LONG SAYS WHERE IT STANDS (2026-11-04: an ask of 189.8 s spent 175 s on neither its CPU nor a named wait, and the next could not be caught from outside): one line per long ask at doubling ages, in the log of the process serving it. A worker's thread forwarding to a child says nothing: the child's says it."""
    told = {}
    while True:
        time.sleep(1.0)
        for line in _where_asks_stand(told, sys._current_frames(), time.time()):
            sys.stderr.write(line + "\n")
            sys.stderr.flush()


def _where_asks_stand(told, frames, now):
    """One look at the asks in flight: [a line for each ask that has reached its next age to say where it stands]. `told`: thread -> (the ask it serves, the age of
    that ask's next line) - a kept connection's thread serves one ask after another, and each says from its own standard."""
    import traceback
    out = []
    for tid in [t for t in told if t not in _ASKS]:
        told.pop(tid, None)
    for tid, a in list(_ASKS.items()):
        f = frames.get(tid)
        age = now - a["at"]
        said = told.get(tid)
        if f is None or age < (said[1] if said is not None and said[0] is a else ASK_STANDS_S):
            continue
        told[tid] = (a, 2 * max(age, ASK_STANDS_S))
        st = traceback.extract_stack(f)
        if any(x.name == "_forwarded" for x in st):
            continue
        where = " < ".join("%s %s:%d" % (x.name, os.path.basename(x.filename), x.lineno) for x in reversed(st[-12:]))
        out.append("%s [ask] pid %d %s (work %s) stands at +%.0f s: %s" % (time.strftime("%Y-%m-%d %H:%M:%S"), os.getpid(), a["path"], a["work"], age, where))
    return out
_BACKTESTS = Replies(24)                      # /backtest replies by what each read (strategy.served): the panel re-asks on every slider move; the engine runs once per run
_SETUPS = Replies(24)                         # /setups replies by (dataset mtime, size, window, names)
_WALLCASES = Memo(512)                        # a name's wall cases over the kept history, by (dataset mtime, name)
_min_locks, _min_locks_guard = {}, Lock()   # (retired 2026-09-26: the minute store shares in-flight months itself; kept empty for _writes_in_flight's check)rows
_ib_lock = Lock()                           # /portfolio: one IBKR OAuth call at a time
def _books_root():
    import paths
    return paths.books_dir()


def _books_defs():
    """Every book defined under the books' folder (paths.BOOKS, 2026-10-25: one home) - none when the folder is absent."""
    import books as B, paths as _paths
    return B.load(str(_paths.BOOKS)) if _paths.BOOKS.exists() else []


def _lots_by_ticker(st):
    """A book's holdings by ticker, {ticker: (qty, entry)} - a mix book's lots of one name summed, the entry volume-weighted (2026-10-25)."""
    out = {}
    for p in st.positions.values():
        q0, e0 = out.get(p.ticker, (0, 0.0))
        out[p.ticker] = (q0 + p.qty, (e0 * q0 + p.entry * p.qty) / (q0 + p.qty) if q0 + p.qty else 0.0)
    return out


def _sleeves_view(st, marks):
    """A MIX BOOK'S SLEEVES as the pane shows them (2026-10-25): each sleeve's cash (negative = borrowed), its base (the money handed at the
    last reset), its money now (cash + its lots at the marks; None when a lot has no mark) and its lots."""
    import mixbook as MB
    out = {}
    for name, v in st.sleeves.items():
        m = MB.money(st, name, marks)
        out[name] = {"cash": round(v["cash"], 2), "base": round(v["base"], 2), "money": None if m is None else round(m, 2), "lots": sorted(p.ticker for p in st.positions.values() if p.sleeve == name)}
    return out


def _books_new(q):
    """A BOOK FROM THE PANE (2026-10-25: paper trading triggered from the Strategy pane, the book added by itself):
    /books/new?mix=<a saved mix>&capital=<dollars>&mode=sim|ibkr-paper (a mode offered: brokers.offered) writes books/<slug>.json - a mix book (rule mix:<name>, the name
    books.slug_of's) - once the mix is whole (books.validate: the saved mix exists; mixbook.definition: every sleeve a saved strategy with
    a universe, its rows naming their candles); the trader, reading the books every round, trades it from its next round. A name already
    a book is refused: the Books pane removes one."""
    import books as B, mix as _mix, mixbook as MB, paths as _paths
    name = (q.get("mix") or "").strip()
    if not name:
        raise ValueError("new book: the saved mix's name")
    try:
        capital = float(q.get("capital") or 0)
    except ValueError:
        raise ValueError("capital: a number of dollars")
    if not (0 < capital <= 100_000_000):
        raise ValueError("capital: a positive number of dollars")
    mode = (q.get("mode") or "").strip()
    if mode not in ("sim", "ibkr-paper"):
        raise ValueError("mode: sim or ibkr-paper (a live book is written by hand)")
    import brokers
    why = brokers.offered().get(mode)                    # what the mode needs is given on this machine, or the reason the page greys it by
    if why is not None:
        raise ValueError("a book in the mode %s %s" % (mode, why))
    slug = B.slug_of(name)
    d = {"name": slug, "rule": B.MIX_RULE + name, "capital": capital, "mode": mode}
    bk = B.validate(d, mixes=_mix.every())
    MB.definition(bk)
    p = _paths.BOOKS / (slug + ".json")
    if p.exists() or any(b.name == slug for b in _books_defs()):
        raise ValueError("a book named %r exists already (%s) - remove it from the Books pane first" % (slug, p.name))
    _paths.BOOKS.mkdir(parents=True, exist_ok=True)
    fileio.write_json(p, d, indent=1)
    return {"ok": True, "name": slug, "mode": mode, "capital": capital, "note": "the trader takes it within a round" + (" - its mirror beside it" if mode != "sim" else "")}


_BROKER_READERS = {}
_BROKER_WORDS = {}                                    # what is asked of the broker -> {"word": its last answer, "beside": the key of the ask that started the read that gave it, "asking": the moment a read under way began (in words), or None}
_BROKER_LOCK = Lock()


def _broker_word(key, read, beside=None):
    """THE BROKER'S WORD AS LAST READ (2026-11-06, the Books pane stood 17 s on every poll: each ask read IBKR's view of each paper book in turn on its
    own path, and with no order resting the live-orders read polls four times 1.5 s apart): an outside fact arrives when it arrives - the reader is
    answered at once with the last answer this server read for `key`, the moment in its own words (a view's `at`), and a read is started when none is
    under way (one at a time a key), its answer the next ask's. Before the first answer lands: {"pending": the moment the read began}.
    A BOOK'S BROKER WORD IS KEYED BY THE LEDGERS IT IS JUDGED BESIDE (2026-11-28): with `beside` (what the asker judges the word against - the
    ledgers' version), the last word is served only when the ask that started its read had the same `beside`; any other word is answered as
    one on its way - the read under way, or one started now under this ask's `beside`. A caller that judges nothing passes none."""
    with _BROKER_LOCK:
        ent = _BROKER_WORDS.setdefault(key, {"word": None, "beside": None, "asking": None})
        if ent["asking"] is None:
            ent["asking"] = time.strftime("%Y-%m-%d %H:%M:%S")

            def go():
                try:
                    w = read()
                except Exception as ex:
                    w = _said.refused("%s: %s" % (type(ex).__name__, str(ex)[:200]))
                with _BROKER_LOCK:
                    ent["word"], ent["beside"], ent["asking"] = w, beside, None
            Thread(target=go, daemon=True, name="the broker's word").start()
        if ent["word"] is not None and (beside is None or ent["beside"] == beside):
            return ent["word"]
        return {"pending": ent["asking"]}


def _broker_view(mode, stand_in=None, book=None, beside=None):
    """THE BROKER'S LIVE VIEW FOR THE PANE (2026-09-26): the adapter's pure read, as last read (_broker_word: the pane answers whatever IBKR's gateway
    is doing - the Sunday maintenance window, a lapsed session, a slow read). One reader per book lives in this process (its session reused); an error
    is said as the view, never swallowed. `beside`: what the word is judged against (_broker_word)."""
    if _VERIFY:                                                        # the verify instance: the sim's word stands in for the broker's (its resting set, its positions)
        return stand_in
    from brokers.ibkr import Ibkr
    rd = _BROKER_READERS.get((mode, book))
    if rd is None:
        rd = _BROKER_READERS[(mode, book)] = Ibkr(mode=mode, book=book)   # one reader per book: it sees the book's own orders and executions (the account's positions are offset by the caller)
    return _broker_word(("view", mode, book), rd.view, beside=beside)


def _broker_said(bv):
    """Whether a view is the broker's word (not an error, not one on its way)."""
    return "error" not in bv and "pending" not in bv


def _broker_quote(tickers):
    """A live quote per name through the machine's paper session (the one broker session the machine has), as last read (_broker_word):
    {ticker: price or None}, {} before the first read lands; a machine without the gateway answers {} and the headline says so."""
    if not tickers or _VERIFY:
        return {}
    from brokers.ibkr import Ibkr
    rd = _BROKER_READERS.get("ibkr-paper")
    if rd is None:
        rd = _BROKER_READERS["ibkr-paper"] = Ibkr(mode="ibkr-paper")
    got = _broker_word(("quote", tuple(tickers)), lambda: rd.quote(list(tickers)))
    return {} if ("pending" in got or "error" in got) else got


def _supervisor_status():
    """THE SUPERVISOR'S STATUS FILE, read in one place (the Books pane and the alert bar): (its json, its age in seconds), or (None, None)
    where there is none - a verify instance has its own state, so no supervisor and no alerts."""
    import paths as _p
    sp = _p.STATE / "supervisor" / "status.json"
    if not sp.exists():
        return None, None
    return fileio.read_json(sp), round(time.time() - fileio.stat(sp).st_mtime)


def _alerts():
    """THE ALERT BAR'S LINES: the alerts for the owner as the supervisor's status names them (its notify key for the owner, the supervisor's own
    word for who acts on an alert, supervisor.OWNER, read from it and never spelt here: a book halted or in trouble, each in its words as they
    stand, saying what resumes it) - who acts on an alert is stated where it is born, never chosen here; every other alert is the sessions'. A
    status that cannot be read is a line of its own: whether a book waits for the owner's word is then unknown, and unknown is not none. A status
    written by a supervisor of other code - one that named the owner's alerts by another word (the minute between a landing's switch and the
    supervisor's reload on the new code) - has none under this code's word, so the bar is empty until the new supervisor's next status."""
    try:
        sv, _age = _supervisor_status()
    except Exception as ex:
        return [{"key": "the supervisor's status cannot be read", "text": "%s: %s" % (type(ex).__name__, str(ex)[:160])}]
    if sv is None:
        return []
    import supervisor                                  # the word is the supervisor's (it is born there); a status exists only beside a supervisor, so an instance with none never loads it
    return [{"key": a["key"], "text": a["text"]} for a in (sv.get("notify") or {}).get(supervisor.OWNER, [])]


def _pct(x, base):
    """x against base in percent (2 dp); None when either is unknown or the base is not positive."""
    return round((x / base - 1) * 100, 2) if (x is not None and base) else None


def _book_state(bk):
    """A book's ledger and its state replayed from it (ledger.replay) - the one way this server reads where a book stands: the pane's view and
    the command door both."""
    import ledger as L
    recs = L.read(str(_books_root()), bk.name)
    return recs, L.replay(bk.name, bk.capital, recs)


def _books_view(facts=False):
    """Every book's definition and state, from the ledger alone (ledger.replay), with the equity by completed date at that
    date's close, the resting orders (the last orders record), the positions marked at the latest close, and the ledger's tail.
    THE COMMAND FACTS (`facts`, /books/facts - 2026-12-12, A COMMAND IS ANSWERED WHERE IT IS PRESSED): per book only what a command on its way
    reads - name, status, reason, heading, takes, pending - and the trader's last round, made by this same code before anything else is read:
    the ledgers and the queues, this machine's own files; no broker word, no quote, no mark, no curve is asked (the pane's each-second read
    while a command waits)."""
    import books as B, ledger as L, dataset_query as _dq
    from brokers.sim import view_of as _sim_view
    import paths as _paths
    bdir = _paths.BOOKS
    if not bdir.exists():
        return {"books": [], "root": str(_books_root())}
    out = []
    fills_by = {}
    served = B.with_mirrors(_books_defs())
    import brokers
    offer = brokers.offered() if not facts else {}                 # WHAT EACH BROKER MODE NEEDS, GIVEN ON THIS MACHINE: a book of a mode not given still shows, with the reason beside its broker's own word
    ledgers = lambda: L.version(str(_books_root()), [b.name for b in served])   # A BOOK'S BROKER WORD IS KEYED BY THE LEDGERS IT IS JUDGED BESIDE (2026-11-28): every ledger this ask serves - more than a verdict reads (its own, its account mates'), so the mate rule stays the account layer's
    for bk in served:                                                # every IBKR book with its mirror right after it (2026-09-29)
        try:
            judged_at = ledgers() if (bk.mode in ("ibkr-paper", "ibkr-live") and not facts) else None   # before the first ledger read that feeds this book's verdict
            recs, st = _book_state(bk)
            pending = [dict(c, waited_s=_waited_s(c)) for c in L.pending_commands(str(_books_root()), bk.name, recs)]   # THE QUEUE'S UNTAKEN LINES, each with the seconds since it was given (the server's clock, the line's moment)
            heading = L.heading(st.status, pending)                     # A COMMAND IS ANSWERED WHERE IT IS PRESSED (2026-12-12): where the queue leads - the ledger's word, beside where the book stands
            cmd_facts = {"name": bk.name, "status": st.status, "reason": st.reason, "heading": heading, "takes": [] if bk.name.endswith(B.MIRROR) else L.takes(heading), "pending": pending}   # THE COMMAND FACTS; WHAT A BOOK TAKES IS ITS STATE'S FACT (2026-12-11), ASKED OF WHERE IT HEADS (2026-12-12): the ledger's word for the status its queue leads to; a mirror takes none - its book's commands reach it
            if facts:
                out.append(cmd_facts)
                continue
            fills_by[bk.name] = [r for r in recs if r["kind"] == "fill"]
            mark_of = lambda tk, d: _dq.close_asof(_dq.named_on(tk, d), d)   # THE LEDGER SPEAKS THE BROKER'S TICKERS (2026-10-08): a position is priced as the security its ticker named on the date
            curve = L.equity_curve(bk.name, bk.capital, recs, mark_of)   # THE EQUITY BY COMPLETED DATE: the ledger's, each position at its last close on or before the date (2026-10-03)
            asof = XT.today()
            marks = {p.ticker: mark_of(p.ticker, asof) for p in st.positions.values()}   # A POSITION'S MARK IS THE PANE'S NOW (2026-10-31: a held name's mark was the day before's close): the latest close known here - the broker's mark or the live quote below takes its place, as the headline's own source does; never the close of the book's last decided day
            mark_at = {p.ticker: (lambda t_: None if t_ is None else t_ // 1_000_000)(_dq.close_asof_start(_dq.named_on(p.ticker, asof), asof)) for p in st.positions.values()}   # A MARK SAYS ITS MOMENT: the start (epoch ms) of the candle that close ends; "IBKR" / "quote" below (2026-10-31: a held name's mark was the day before's close): the latest close known here - the broker's mark or the live quote below takes its place, as the headline's own source does; never the close of the book's last decided day
            if curve:
                equity = curve[-1][1]                                # AT THE LAST CLOSE = the equity at the last completed date (None: a held name has no price yet - said, never guessed)
            else:
                vals = dict(marks)                                   # each position at the latest close known (the marks above)
                equity = None if any(v is None for v in vals.values()) else st.cash + sum(p.qty * vals[p.ticker] for p in st.positions.values())
            last_orders = L.last_orders(recs)
            out.append({**cmd_facts, "mode": bk.mode, "rule": bk.rule, "rule_words": _ec_words(bk), "list": bk.list, "slots": bk.slots, "capital": st.capital, "capital_file": bk.capital, "repick": bk.repick,
                        "last_t": st.last_t, "picked_on": st.picked_on, "names": st.names, "cash": round(st.cash, 2), "equity": round(equity, 2) if equity is not None else None, "ret": _pct(equity, st.capital),
                        "positions": [{"ticker": p.ticker, "sid": _dq.named_on(p.ticker, st.last_t or XT.today()), "qty": p.qty, "entry": p.entry, "t": p.t, "why": p.why, "mark": marks.get(p.ticker), "mark_pct": _pct(marks.get(p.ticker), p.entry), "sleeve": p.sleeve} for p in st.positions.values()],   # re-marked below when the headline has a live source
                        "mix": bk.mix, "sleeves": _sleeves_view(st, marks) if bk.mix is not None else None,   # A MIX BOOK (2026-10-25): the mix it trades and its sleeves' money
                        "list_tickers": {sid: _dq.ticker_on(sid, XT.today()) for sid in (bk.list.get("names") or []) if sid in _dq._load()["by_t"]},   # the book's list names securities by id; the pane shows the tickers they carry
                        "resting": (last_orders or {}).get("orders", []), "resting_from": (last_orders or {}).get("from"), "opening_ends": L.opening_ends(recs),
                        "curve": curve, "maxdd": L.max_drawdown(curve), "fills": sum(1 for r in recs if r["kind"] == "fill"), "tail": recs[-30:]})
            out[-1]["not_given"] = offer.get(bk.mode)
            out[-1]["equity_now"] = None                                        # THE HEADLINE IS NOW (2026-09-26): a paper book's from the broker's verdict, a sim book's from its positions at a live quote; None = the pane says "at the last close"
            if bk.mode in ("ibkr-paper", "ibkr-live"):                   # THE BROKER'S WORD, intraday (2026-09-26): asked of IBKR by this server when the pane asks
                bv = _broker_view(bk.mode, stand_in=(_sim_view(_lots_by_ticker(st), [B.Order(**o) for o in (last_orders or {}).get("orders", []) if o.get("coid") not in {r.get("coid") for r in recs if r["kind"] == "fill"}]) if _VERIFY else None), book=bk.name,
                                  beside=judged_at)                     # A BOOK'S BROKER WORD IS KEYED BY THE LEDGERS IT IS JUDGED BESIDE (2026-11-28): a reading begun beside other ledgers is not this book's word - pending until one begun beside these lands
                waits = None
                if _broker_said(bv):                                    # the account's positions less the OTHER books' holdings on it = this book's (several books on one account, 2026-09-28) - the account layer's one rule
                    import account as _A
                    try:
                        others = _A.others_holdings(_books_defs(), _books_root(), bk)
                    except _A.Waiting as w:                       # a mate whose ledger cannot be replayed: this book WAITS, as the trader says - its own ledger is whole (2026-10-03)
                        waits, others = str(w), None
                    if others is not None:
                        pos = {}
                        for tk, p in (bv.get("positions") or {}).items():
                            q = p["qty"] - others.get(tk, 0)
                            if q > 0:
                                pos[tk] = dict(p, qty=q)
                        bv = dict(bv, positions=pos)
                today_ny = XT.today()
                vd = None if waits else B.broker_verdict(out[-1]["resting"], st.by_ticker(), bv, cash=st.cash, recorded=[r for r in recs if r["kind"] == "fill" and r["t"] == today_ny], judged=L.judged(recs)) if _broker_said(bv) else None
                now_at = ledgers()                                      # after the last ledger read that fed the verdict (the mates' through the account layer)
                if now_at != judged_at:                                 # THE LEDGERS MOVED UNDER THE ASK: what was judged no longer stands beside these - the word on its way, a read started beside them
                    moved = _broker_view(bk.mode, stand_in=None, book=bk.name, beside=now_at)
                    bv, vd, waits = (moved if (moved is not None and "pending" in moved) else {"pending": time.strftime("%Y-%m-%d %H:%M:%S")}), None, None
                out[-1]["broker"] = {"view": bv, "verdict": vd, "waiting": waits}   # waiting: the mate whose ledger cannot be replayed, in the trader's words
                out[-1]["equity_now"] = vd.get("equity_now") if vd else None
                if _broker_said(bv):                                    # the rows at the broker's own marks - the headline's source (a ticker IBKR does not mark keeps the latest close)
                    for tk, pv in (bv.get("positions") or {}).items():
                        if pv.get("mark") is not None and tk in marks:
                            marks[tk] = float(pv["mark"]); mark_at[tk] = "IBKR"
            elif bk.mode == "sim" and _gateway_here():
                if not st.positions:
                    out[-1]["equity_now"] = round(st.cash, 2)                   # flat: the cash is the equity, now and at the close
                else:
                    held_ = st.by_ticker()
                    q = _broker_quote(sorted(held_))
                    if all(q.get(tk) is not None for tk in held_):
                        out[-1]["equity_now"] = round(st.cash + sum(qty * q[tk] for tk, qty in held_.items()), 2)
                        out[-1]["marks_now"] = {tk: q[tk] for tk in held_}
                        marks.update({tk: q[tk] for tk in held_ if tk in marks})   # the rows at the live quote - the headline's source
                        mark_at.update({tk: "quote" for tk in held_ if tk in marks})
            out[-1]["positions"] = [dict(r, mark=marks.get(r["ticker"]), mark_pct=_pct(marks.get(r["ticker"]), r["entry"]), mark_at=mark_at.get(r["ticker"])) for r in out[-1]["positions"]]   # A POSITION'S MARK IS THE PANE'S NOW (2026-10-31)
            if bk.mix is not None:
                out[-1]["sleeves"] = _sleeves_view(st, marks)
        except Exception as ex:                          # ONE BOOK'S LEDGER, ONE BOOK'S TROUBLE (2026-09-28): a ledger that cannot be replayed is served as such, the other books as themselves - it blacked out the whole pane
            cmd_facts = {"name": bk.name, "status": "unreplayable", "reason": "the ledger cannot be replayed - %s: %s" % (type(ex).__name__, str(ex)[:300]), "heading": "unreplayable", "takes": [], "pending": []}   # takes none: without a state no state command is taken (the replay at the command door refuses as this does)
            if facts:
                out.append(cmd_facts)
                continue
            out.append({**cmd_facts, "mode": bk.mode, "not_given": offer.get(bk.mode), "rule": bk.rule, "rule_words": _ec_words(bk), "list": bk.list, "slots": bk.slots, "capital": bk.capital, "repick": bk.repick, "costs": getattr(bk, "costs", None), "positions": [], "fills": 0, "cash": None, "equity": None, "curve": [], "resting": [], "last_t": None})
            if bk.mode in ("ibkr-paper", "ibkr-live"):                # THE BROKER'S WORD STANDS WHATEVER THE LEDGER'S STATE: the account's positions, orders and fills for this book are facts the broker holds - the one thing to look at when the ledger cannot be replayed
                try:
                    out[-1]["broker"] = {"view": _broker_view(bk.mode, stand_in=None, book=bk.name), "verdict": None}
                except Exception as ex2:
                    out[-1]["broker"] = {"view": None, **_said.refused(str(ex2)[:200])}
    if facts:
        return {"books": out, "trader": _trader_round(), "facts": True}
    for b in out:
        b["ret_now"] = _pct(b.get("equity_now"), b.get("capital"))   # THE PANE RENDERS, THE SERVER COMPUTES (2026-10-03): the returns, not the browser
    by_name = {b["name"]: b for b in out}
    for b in out:
        if b["name"].endswith(B.MIRROR):                               # THE MIRROR'S ROW (2026-09-29): named as its book's, with the gap against it
            b["mirror_of"] = b["name"][:-len(B.MIRROR)]
            pb = by_name.get(b["mirror_of"])
            if pb is not None:
                b["gap"] = _mirror_gap(pb, b, fills_by.get(pb["name"], []), fills_by.get(b["name"], []))
    gw = None
    if any(b["mode"] in ("ibkr-paper", "ibkr-live") for b in out) and not _VERIFY:   # the broker session beside the IBKR books, as its owner last wrote it (a verify instance has none)
        try:
            from brokers import session as _S              # THE SESSION FACT (2026-09-29): the owner's word, read - this process polls nothing and logs in nowhere
            gw = _S.summary(_S.read())
        except Exception as ex:
            gw = {"up": False, **_said.refused(str(ex)[:120])}
    sv = None                                                          # THE SUPERVISOR'S STATUS (2026-09-26): written every 2 s to .local/supervisor/status.json by app/supervisor.py; the pane's line reads it
    try:
        sv, sv_age = _supervisor_status()
        if sv is not None:
            sv = {"now": sv.get("now"), "age_s": sv_age, "host": sv.get("host"), "port": sv.get("supervisor", {}).get("port"), "head": (sv.get("code") or {}).get("head"), "behind": (sv.get("code") or {}).get("behind"),
                  "gate": ((sv.get("code") or {}).get("gate") or {}).get("ok"), "children": {c["name"]: ("up %ds" % c["uptime_s"] if c.get("alive") else (c.get("blocked") or ("paused" if c.get("paused_s") else "starting"))) for c in sv.get("children", [])},
                  "active": (sv.get("notify") or {}).get("active", [])}
    except Exception as ex:
        sv = _said.refused(str(ex)[:120])
    return {"books": out, "root": str(_books_root()), "gateway": gw, "supervisor": sv, "verify": _VERIFY, "trader": _trader_round()}


def _waited_s(line):
    """The whole seconds since a queue line was given (its `at`, written by _books_cmd in this machine's clock); None for a line with no moment."""
    if not line.get("at"):
        return None
    return round(time.time() - time.mktime(time.strptime(line["at"], "%Y-%m-%d %H:%M:%S")))


def _trader_round():
    """THE TRADER'S LAST ROUND, AS ITS MARKER SAYS (rounds.trader_marker, the supervisor's reader too): the moment of its last word, the phase it
    named, its age, whether it is silent (older than the waits of rounds.SILENT_ROUNDS rounds: the supervisor's alert) and the wait between rounds -
    so the pane tells a wait of seconds from a trader that is not running. None where no trader has written one (a proving instance)."""
    import rounds
    d = rounds.trader_marker()
    if d is None:
        return None
    return {"at": d.get("at"), "phase": d.get("phase"), "age_s": d["age_s"], "silent": d["stale"], "wait_s": rounds.ROUND_SECS}


def _start_apart(bat, root, *words):
    """Start `bat`, named from `root`, in a console of its own titled Orchard, standing in `root`, a child of no process here: cmd's `start`
    starts it and is gone.
    THE LINE IS WRITTEN WHOLE: `start` takes its first word as the title only when that word is in quotes, and an unquoted one as the program to
    run - and a list of words is quoted by Python only where a word holds a space. The launcher is named from `root` because the cmd that `start` opens for it
    loses the quotes of a whole path. `words`: more of `start`'s own (a rig's /B: no window)."""
    import subprocess
    line = 'cmd /c start "Orchard" %s/D "%s" %s' % ("".join(w + " " for w in words), root, bat)
    return subprocess.Popen(line, cwd=str(root), stdin=subprocess.DEVNULL if words else None, creationflags=subprocess.CREATE_NO_WINDOW if words else subprocess.CREATE_NEW_CONSOLE, close_fds=True)


def _launcher_of(sup, root):
    """THE LAUNCHER THAT KEEPS THIS SUPERVISOR: the process that started it, alive now, when that is a cmd running `root`'s app/launch.bat -> Proc, else
    None. Read from the supervisor upward (procs.parent), never from a window's title. A virtual environment's python.exe starts the interpreter with its
    own words, so a process of the supervisor's own words is the supervisor still. The launcher's file is the one its command line names, from
    `root` where it names it so: what started this root's supervisor by that name is this root's."""
    import ntpath
    if sup is None or not procs.running(sup):
        return None
    words, up = procs.command(sup), procs.parent(sup)
    while up is not None and words and procs.command(up) == words:
        up = procs.parent(up)
    if up is None or ntpath.basename(procs.program(up) or "").lower() != "cmd.exe":
        return None
    runs = re.search(r"\s/[ck]\s+(.+)$", procs.command(up) or "", re.I)
    file = runs.group(1).strip('" ') if runs else ""
    same = lambda p: ntpath.normcase(ntpath.normpath(str(p)))
    return up if file and same(ntpath.join(str(root), file)) == same(Path(root) / "app" / "launch.bat") else None


def _relaunch_in(root, state, *words):
    """THE SUPERVISOR OF `root` STARTED AGAIN, ITS TREE WITH IT (this server too, two seconds on). THE LAUNCHER'S LOOP IS WHAT STARTS A SUPERVISOR
    (app/launch.bat): the supervisor named by its pid file is ended, and the launcher that keeps it starts the next. A launcher is opened only where none
    is known to stand - no supervisor heard, or started by something else. Not known opens one: a launcher too many says the port is held and tries again,
    a launcher too few leaves the machine down. The launcher itself is never ended. The stop flag is cleared first, so its loop goes on.
    -> (what it is doing, the thread that ends the old one)."""
    import threading
    flag = state / "stop"
    if flag.exists():
        flag.unlink()
    old = None
    try:
        old = procs.heard(fileio.read_text(state / "supervisor.pid"))      # the supervisor as it said itself: its pid and its moment
    except OSError:
        pass
    keeper = _launcher_of(old, root)
    if keeper is None:
        _start_apart(r"app\launch.bat", root, *words)

    def end_old():
        time.sleep(2.0)
        if old is not None:
            procs.kill_tree(old)                                       # only while it is that supervisor, and its tree by birth
    ending = threading.Thread(target=end_old, daemon=True)
    ending.start()
    return {"ok": True, "keeper": "a new console running app/launch.bat" if keeper is None else "the launcher that runs (process %d) starts it again" % keeper.pid, "ending": None if old is None else old.pid,
            "note": "this server goes with the old supervisor; the new one answers in about half a minute"}, ending


def _relaunch():
    """This machine's supervisor started again (_relaunch_in), whichever version's folder this server runs from. Returns what it is doing."""
    import paths as _p
    if os.name != "nt":
        raise ValueError("relaunch: the keeper is launch.bat - a Windows machine's")
    return _relaunch_in(_p.CHECKOUT, _p.STATE / "supervisor")[0]


def _start_apart_selftest(chk):
    """A RELAUNCH, ON STAND-INS: a root of the rig's own with a launcher that loops as the real one does and a supervisor that says its pid, each writing a
    line when it starts; and a program by the window title's own name, which a title `start` does not take as one would run. No window; nothing of
    the machine's is read, started or ended. What it does not see: a console on the screen, and the real supervisor under the real launcher."""
    if os.name != "nt":
        return
    import scratch
    import subprocess
    loop = ('@echo off\r\ncd /d "%~dp0.."\r\necho up>> launchers.txt\r\n:again\r\n"' + sys.executable + '"  "app\\supervisor.py" --run\r\nif exist over exit\r\ngoto again\r\n').encode("mbcs")
    sup_py = ("import sys, time\nfrom pathlib import Path\nsys.path.insert(0, %r)\nimport procs\nroot = Path(__file__).resolve().parent.parent\n"
              "(root / 'state').mkdir(exist_ok=True)\nwith open(root / 'supervisors.txt', 'a') as f:\n    f.write(procs.said(procs.me()) + '\\n')\n"
              "(root / 'state' / 'supervisor.pid').write_text(procs.said(procs.me()))\nend = time.time() + 120\n"
              "while time.time() < end and not (root / 'over').exists():\n    time.sleep(0.05)\n" % str(HERE.parent / "library"))

    def lines(f):
        return f.read_text(encoding="utf-8").split() if f.exists() else []

    def until(true, secs=30):
        end = time.time() + secs
        while time.time() < end and not true():
            time.sleep(0.05)
        return true()
    hidden = {"stdin": subprocess.DEVNULL, "stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL, "creationflags": subprocess.CREATE_NO_WINDOW}
    words = lambda root, name: 'cmd /c ""%s" "' % (root / "app" / name)            # as Windows starts a .bat that is opened
    starts = {"a launcher opened by its file": lambda root: subprocess.Popen(words(root, "launch.bat"), cwd=str(root), **hidden),
              "a launcher a relaunch opened": lambda root: _start_apart(r"app\launch.bat", root, "/B"),
              "no supervisor": None,
              "a supervisor no launcher started": lambda root: subprocess.Popen([sys.executable, str(root / "app" / "supervisor.py")], **hidden),
              "a supervisor another file's loop started": lambda root: subprocess.Popen(words(root, "other.bat"), cwd=str(root), **hidden)}
    for (what, start), folder in zip(starts.items(), ("plain", "a name of words", "a & b (c)", "plain", "plain")):
        root = Path(scratch.folder(prefix="orchard-relaunch-")).resolve() / folder
        (root / "app").mkdir(parents=True)
        (root / "app" / "launch.bat").write_bytes(loop)
        (root / "app" / "other.bat").write_bytes(loop.replace(b"launchers.txt", b"others.txt"))
        (root / "app" / "supervisor.py").write_text(sup_py, encoding="utf-8")
        (root / "Orchard.bat").write_bytes(b'@echo off\r\necho x > "%~dp0title.txt"\r\nexit\r\n')
        ups, sups = (lambda: len(lines(root / "launchers.txt"))), (lambda: [procs.heard(x) for x in lines(root / "supervisors.txt")])
        stands = what.startswith("a launcher")
        try:
            if start is not None:
                start(root)
                until(lambda: len(sups()) == 1 and lines(root / "state" / "supervisor.pid"))
            first, were = sups(), ups()
            keeper = _launcher_of(first[0], root) if first else None
            said, ending = _relaunch_in(root, root / "state", "/B")
            ending.join(60)
            again = until(lambda: len(sups()) > len(first) and (stands or ups() > were))
            time.sleep(1.0)                                                     # a launcher too many would have said so by now
            new = ups() - were
            if stands:
                ok = len(first) == 1 and were == 1 and keeper is not None and new == 0 and procs.running(keeper) and again and _launcher_of(sups()[-1], root) == keeper and ("process %d" % keeper.pid) in said["keeper"]
            else:
                ok = keeper is None and new == 1 and again and said["keeper"].startswith("a new console")
            chk("A RELAUNCH, %s (in a folder named %r): %s; the old supervisor is ended and a new one stands" % (what.upper(), folder, "nothing is started beside it, and it starts the next" if stands else "one launcher is started"),
                ok and not procs.alive(first) and len(first) == (start is not None) and not (root / "title.txt").exists(), (said, were, new, again, first, keeper, sups(), (root / "title.txt").exists()))
        finally:
            (root / "over").write_text("x")
            until(lambda: not procs.alive([p for p in sups() if p is not None]), 20)


def _ticker_now(sid):
    """A request names a security by its permanent id; the stores keyed by ticker (the SEC quarters, the guidance, the earnings
    announcements) are read under the ticker it carries today - None once another security took it. An unknown id is refused."""
    import dataset_query as dq
    m = dq._load()["by_t"].get(sid)
    if m is None:
        raise dq.NoSuchSecurity(sid)
    return dq.ticker_now(m)


def _account_cmd(q):
    """Append an account command for the trader: flatten&ticker=X, or repair&book=B&date=YYYY-MM-DD."""
    import books as B, re as _re
    cmd = (q.get("cmd") or "").strip()
    if cmd == "flatten":
        tk = q.get("ticker") or ""
        if not _re.match(r"^[A-Za-z0-9.\-]{1,10}$", tk):
            raise ValueError("flatten: a ticker")
        book = (q.get("book") or "").strip()
        if book and not any(b.name == book for b in _books_defs()):
            raise ValueError("no book named %r" % book)
        line = {"cmd": "flatten", "ticker": tk, "book": book} if book else {"cmd": "flatten", "ticker": tk}
    elif cmd == "assign":
        book = (q.get("book") or "").strip(); coid = (q.get("coid") or "").strip()
        if not any(b.name == book for b in _books_defs()):
            raise ValueError("no book named %r" % book)
        if not _re.match(r"^[A-Za-z0-9_.\-]{4,80}$", coid):
            raise ValueError("assign: a client id")
        line = {"cmd": "assign", "book": book, "coid": coid}
    elif cmd == "repair":
        book = (q.get("book") or "").strip(); day = (q.get("date") or "").strip()
        if not any(b.name == book for b in _books_defs()):
            raise ValueError("no book named %r" % book)
        if not _re.match(r"^\d{4}-\d{2}-\d{2}$", day):
            raise ValueError("repair: a date YYYY-MM-DD")
        line = {"cmd": "repair", "book": book, "date": day}
    else:
        raise ValueError("account command %r (flatten&ticker=X[&book=B] | repair&book=B&date=D | assign&book=B&coid=C)" % cmd)
    import account as _A
    _A.queue_command(_A.root_of(_books_root()), line)
    return {"ok": True, "queued": line}


def _mirror_gap(paper, mirror, pf, mf):
    """REALITY AGAINST ITS SIMULATION (2026-09-29): the equity gap now and at the last close (paper minus mirror: positive = reality did
    better), and per order the fill price on both sides where both placed it - the same date, name, side and why, pieces averaged
    by quantity - the last twelve."""
    def agg(fills):
        d = {}
        for r in fills:
            k = (r["t"], r["ticker"], r["side"], r.get("why"))
            q, px = int(r["qty"]), float(r["price"])
            a = d.setdefault(k, [0, 0.0]); a[0] += q; a[1] += q * px
        return {k: (v[0], v[1] / v[0]) for k, v in d.items() if v[0]}
    P, M = agg(pf), agg(mf)
    rows = []
    for k in sorted(set(P) & set(M), reverse=True)[:12]:
        (pq, pp), (mq, mp) = P[k], M[k]
        rows.append({"t": k[0], "ticker": k[1], "side": k[2], "why": k[3], "paper": round(pp, 4), "mirror": round(mp, 4), "per_share": round(pp - mp, 4), "paper_qty": pq, "mirror_qty": mq})
    en = paper.get("equity_now"), mirror.get("equity_now")
    eq = paper.get("equity"), mirror.get("equity")
    return {"equity_now": round(en[0] - en[1], 2) if None not in en else None, "equity": round(eq[0] - eq[1], 2) if None not in eq else None, "fills": rows}


def _books_cmd(name, cmd):
    """Append a command line for the trader; the book (or a book's mirror) must exist, the command be one the ledger names, and a state command one
    the book takes where it heads - its replayed status after the commands on their way (ledger.takes of ledger.heading: WHAT A BOOK TAKES IS ITS
    STATE'S FACT, 2026-12-11; A COMMAND IS ANSWERED WHERE IT IS PRESSED, 2026-12-12), refused in words that name what is on its way."""
    import books as B, re as _re, ledger as _L
    value = None
    if cmd.startswith("capital:"):                                     # THE CAPITAL COMMAND (2026-09-28): capital:<dollars> - the allocation set from the pane
        try:
            value = float(cmd.split(":", 1)[1])
        except ValueError:
            raise ValueError("capital: a number of dollars")
        if not (0 < value <= 100_000_000):
            raise ValueError("capital: a positive number of dollars")
        cmd = "capital"
    if cmd not in _L.COMMANDS:
        raise ValueError("command %r (%s | capital:<dollars>)" % (cmd, " | ".join(_L.STATE_COMMANDS)))
    if name.endswith(B.MIRROR):
        raise ValueError("a mirror takes the commands of its book - address %s" % name[:-len(B.MIRROR)])   # THE MIRROR HAS NO CONTROLS (2026-09-29: only the paper is controlled; the mirror receives it)
    bk = next((b for b in _books_defs() if b.name == name), None)
    if not _re.match(r"^[a-z0-9_\-]{1,40}$", name) or bk is None:
        raise ValueError("no book named %r" % name)
    if cmd in _L.STATE_COMMANDS:                                        # judged where the book heads (ledger.heading): a resume on its way takes no second resume
        recs, st = _book_state(bk)
        waiting = _L.pending_commands(str(_books_root()), name, recs)
        taken = _L.takes(_L.heading(st.status, waiting))
        on_way = [c for c in waiting if c.get("cmd") in _L.STATE_COMMANDS]
        if cmd not in taken and on_way:
            raise ValueError("book %s has %s on its way since %s: it takes %s - not %s" % (name, " then ".join(c["cmd"] for c in on_way), (str(on_way[0].get("at") or "")[11:] or "a moment not written"), " or ".join(taken) or "no command", cmd))
        if cmd not in taken:
            raise ValueError("book %s is %s: it takes %s - not %s" % (name, st.status, " or ".join(taken) or "no command", cmd))
    targets = [name] + ([name + B.MIRROR] if bk.mode in ("ibkr-paper", "ibkr-live") else [])   # ONE COMMAND, TWO QUEUES (2026-09-29): the book's and its mirror's
    line = {"cmd": cmd, "at": time.strftime("%Y-%m-%d %H:%M:%S"), **({"value": value} if value is not None else {})}
    for tg in targets:
        _L.queue_command(_books_root(), tg, line)
    return {"ok": True, "name": name, "cmd": cmd + ((" %s" % "{:,.0f}".format(value)) if value is not None else ""),
            "note": "the trader takes it within a round" + (" - the resting entries re-sized now, held names resize at the next open" if value is not None else "") + (" - the mirror with it" if len(targets) > 1 else "")}


def _ibkr_dir():
    """The broker's files: the instance's own (paths.IBKR) - the live account's key files are there, so an instance with a state of its own (a
    verify instance) holds none and can never read the live account, whatever its environment gives (2026-10-02: these were read from the code
    folder's .local, the live machine's, whatever the instance)."""
    import paths
    return paths.IBKR


_ib_client = None                                  # cached OAuth SESSION (not account data): the token handshake is the slow, 504-prone part — reuse it across fetches, rebuild on failure


def _ib_discard():
    """The ONLY way to drop the cached client: stop its keep-alive thread, close its session, THEN
    forget it. An IbkrClient(use_oauth=True) runs ibind's Tickler — a 60-second keep-alive thread.
    On 2026-08-24 the bare `_ib_client = None` drop paths leaked 1,382 of them over one
    failing-gateway morning (2 per 45-second Portfolio poll), each re-handshaking the gateway
    forever: ~23 cores, machine-wide, invisible. A reference may only be dropped DEAD."""
    global _ib_client
    c, _ib_client = _ib_client, None
    if c is None:
        return
    for stop in (lambda: c.stop_tickler(timeout=5), c.close):
        try:
            stop()
        except Exception:
            pass                                     # a half-dead client must still be droppable; stop_tickler's event alone ends the thread even when the join times out


def _ibkr_client(keys):
    global _ib_client
    if _ib_client is None:
        from brokers.ibkr import oauth_client
        _ib_client = oauth_client(keys, _ibkr_dir())        # the one construction (library/brokers/ibkr.py); cached here: exactly ONE keep-alive thread, stopped only by _ib_discard
    return _ib_client


def _ibkr_oauth_snapshot(keys):
    """Positions + open stop orders + account summary via IBKR's Web API using
    Self-Service OAuth 1.0a (no TWS needed — headless, like the Claude connector).
    Read-only usage: this code only ever GETs account state; nothing cached.
    One retry with a FRESH handshake: an expired session token or an IBKR
    gateway blip (5xx — common in their nightly reset window) must not need a
    human to press refresh twice."""
    global _ib_client
    last_err = None
    for attempt in (0, 1):
        try:
            snap = _ibkr_snapshot_via(_ibkr_client(keys))
            if attempt == 0 and snap.get("stopsError"):   # HALF-STALE session (nightly-maintenance aftermath): positions answer but the orders snapshot is dead/empty — only a FRESH brokerage session revives it, so rebuild and retry once before reporting
                _ib_discard()
                last_err = RuntimeError(snap["stopsError"])
                continue
            return snap
        except Exception as e:
            last_err = e
            _ib_discard()                            # stale session or mid-handshake failure: rebuild from scratch on the retry — through the one door that stops the old thread
    msg = str(last_err)
    if any(code in msg for code in ("502", "503", "504")):
        return _said.refused("IBKR gateway timeout (their side, transient — usually the nightly reset window around 23:45–01:00 ET). Try again in a minute.")
    raise last_err


def _gateway_here():
    """Whether this machine runs the gateway (brokers.gateway_here, the supervisor's one rule): a sim book's live quote is asked of its session."""
    import brokers
    return brokers.gateway_here()


def _portfolio(root=None):
    """THE PORTFOLIO PANE'S ANSWER (/portfolio): the live account read with its keys (brokers.live_keys: settings, and the key files in the
    instance's broker folder) - or, where what the pane needs is not given (brokers.offered, the answer the page greys the pane by), the
    refusal in its words: the settings and the key files by name and where each goes, never a value.
    `root`: the checkout whose .env is read (a rig's, which gives none); this one's otherwise."""
    import brokers
    why = brokers.offered(root)["portfolio"]
    if why is not None:
        return _said.refused(why)                    # the page never asks it so (it greys the pane with these words); an ask that arrives anyway is refused by the same answer
    keys = brokers.needs("portfolio", root)
    try:
        return _ibkr_oauth_snapshot(keys)
    except Exception as e:
        return _said.refused("portfolio fetch failed: " + str(e)[:200])


def _ibkr_snapshot_via(c):
    accts = c.portfolio_accounts().data or []
    if not accts:
        return _said.refused("OAuth connected but no accounts returned")
    aid = accts[0].get("accountId") or accts[0].get("id")
    pos_raw = c.positions(aid).data or []
    def _f(x):
        try:
            return None if x is None else float(x)
        except (TypeError, ValueError):
            return None
    pos = [{"t": p.get("contractDesc") or p.get("ticker") or "?", "sec": p.get("assetClass"),
            "cur": p.get("currency"), "qty": float(p.get("position") or 0),
            "avgCost": round(float(p.get("avgCost") or p.get("avgPrice") or 0), 4),
            "last": _f(p.get("mktPrice")),           # IBKR's own mark — includes pre/after-market and the overnight session (our daily bars only know the last close)
            "uPnl": _f(p.get("unrealizedPnl"))}
           for p in pos_raw if p.get("position")]
    stops, open_orders, orders_err, orders_seen = [], [], None, 0
    try:
        orders = []
        for _ in range(3):                            # a FRESH brokerage session's first /orders snapshot is often empty — poll again briefly before believing "no orders"
            orders = (c.live_orders().data or {}).get("orders", []) or []
            if orders:
                break
            time.sleep(1.0)
        orders_seen = len(orders)
        for o in orders:
            row = {"t": o.get("ticker") or o.get("contractDesc") or "?", "action": o.get("side"),
                   "type": o.get("orderType"), "qty": float(o.get("totalSize") or 0),
                   "px": float(o.get("price") or 0) or None,
                   "stop": float(o.get("stop_price") or o.get("auxPrice") or 0) or None,
                   "status": o.get("status")}
            if (o.get("orderType") or "").upper().startswith(("STP", "STOP", "TRAIL")):
                stops.append(row)
            st = (o.get("status") or "").lower().replace("_", "").replace(" ", "")
            if st in ("presubmitted", "submitted", "pendingsubmit"):   # WORKING orders only — fills belong to the trades section; stops also feed the position table
                open_orders.append(row)
    except Exception as e:                            # NEVER swallow silently: an orders-feed failure must reach the UI as a failure, not render as "no stops" (a false all-unprotected read)
        orders_err = _said_of(e)
    trades = []
    trades_err = None
    try:                                              # executions, last ~7 days (the iserver window; deeper history = Portfolio Analyst / Flex, not wired).
        agg = {}                                      # one order often prints as MANY partial executions — aggregate per (symbol, side, day): Σqty at fill-VWAP
        for t_ in (c.trades(days="7").data or []):
            sym = t_.get("symbol") or t_.get("ticker") or "?"
            side = (t_.get("side") or "?")[:1].upper()
            when = t_.get("trade_time_r") or t_.get("trade_time") or 0
            try:
                ms = float(when)
            except (TypeError, ValueError):
                ms = 0
            day = XT.at_ms(ms).strftime("%Y-%m-%d") if ms else "?"
            qty, px = float(t_.get("size") or 0), float(t_.get("price") or 0)
            k = (sym, side, day)
            a = agg.setdefault(k, {"t": sym, "side": side, "qty": 0.0, "dollars": 0.0, "when": 0, "fills": 0})
            a["qty"] += qty; a["dollars"] += qty * px; a["when"] = max(a["when"], ms); a["fills"] += 1
        for a in agg.values():
            trades.append({"t": a["t"], "side": a["side"], "qty": a["qty"],
                           "px": (a["dollars"] / a["qty"]) if a["qty"] else None,
                           "when": a["when"], "fills": a["fills"]})
    except Exception as e:                            # surface, don't swallow: an empty trades table must read as "feed down", not "no activity"
        trades_err = _said_of(e)
    netliq = cash = None
    summary_err = None
    try:
        s = c.account_summary(aid).data or {}

        def _amt(x):
            if isinstance(x, dict):
                x = x.get("amount")
            if isinstance(x, str):
                x = "".join(ch for ch in x if ch.isdigit() or ch in ".-")
            try:
                return float(x) or None
            except (TypeError, ValueError):
                return None
        netliq = _amt(s.get("netLiquidationValue") or s.get("netliquidation"))   # the OAuth gateway returns flat camelCase keys, not the {amount} shape
        cash = _amt(s.get("totalCashValue") or s.get("totalcashvalue"))
    except Exception as e:                            # surface, don't swallow: a blank net-liq must read as "feed down", not a real $0
        summary_err = _said_of(e)
    for p_ in pos:                                    # each stock position carries its latest daily Wilder ATR(14) (viz/indicators.py, the chart's atr:14) — the rows' "ATRs to the stop" read it
        p_["atr"] = None
        if p_.get("sec") == "STK" and p_.get("t"):
            try:
                import indicators as _ind
                col = _ind.indicators(["atr:14"], ticker=p_["t"], res="1D")["cols"].get("atr:14") or []
                p_["atr"] = next((v for v in reversed(col) if v is not None), None)
            except Exception:
                p_["atr"] = None
    import portfolio as _pf
    snap = {"positions": pos, "stops": stops, "stopsError": orders_err if orders_err else ("orders snapshot EMPTY after 3 polls (gateway warm-up quirk?)" if (orders_seen == 0 and pos) else None)}
    rows_, totals_ = _pf.rows(snap)                    # THE PANE'S ROWS, COMPUTED HERE (library/portfolio.py, 2026-10-03): IBKR's mark and P&L, one source each
    return {"account": aid, "netLiq": netliq, "cash": cash, "positions": pos, "stops": stops, "rows": rows_, "totals": totals_,
            "orders": open_orders, "trades": trades, "transport": "oauth",
            "tradesError": trades_err, "summaryError": summary_err,
            "stopsError": orders_err if orders_err else ("orders snapshot EMPTY after 3 polls (gateway warm-up quirk?)" if (orders_seen == 0 and pos) else None)}


def _nullctx():
    """NO PER-NAME MINUTE LOCK ANY MORE (2026-09-26): a 6-month ask used to queue behind a 5-year fetch of the same name until every month had
    landed. Months in flight are asked once (candles._held: one ask per name at a time, whoever asks) and the candle archive serializes its own
    writes, so no request waits for another request's work it does not need."""
    import contextlib
    return contextlib.nullcontext()

# Browser-liveness state for the auto-exit watchdog (launch.bat mode): the page
# heartbeats /ping every 10s and beacons /bye when a tab closes, so the server can
# shut itself down instead of dangling after the browser is gone.
_hb = {"last": time.time(), "seen": False, "bye": None, "active": 0, "posts": 0, "started": time.time()}   # active: every in-flight request; posts: the in-flight WRITES among them
_hb_lock = Lock()





def _ec_words(bk):
    """A book's rule in words and its candle size: what the Books pane says - the saved strategy it trades by its name. A MIX BOOK'S
    (2026-10-25): the mix's sleeves with their allocations, its reset and its borrowing, as saved."""
    if bk.mix is not None:
        import mix as _mix
        M = _mix.every().get(bk.mix)
        if M is None:
            return "the mix %s - not among the saved mixes" % bk.mix
        return "the mix %s: %s · reset %s · borrowing %g %% a year" % (bk.mix, ", ".join("%s × %g" % (s["name"], s["allocation"]) for s in M["sleeves"]),
                                                                        "never" if M["reset"] == _mix.NEVER else "at each %s candle" % XT.words(M["reset"]), 100 * float(M["borrowing"]))
    return "the saved strategy %s · %s candles" % (bk.saved, XT.words(bk.res))

class _ClientGone(Exception):
    """The browser went away mid-request (a superseded fetch aborted, F5, a closed tab): the request is over and nobody is left to
    reply to - the one failure a handler may swallow."""


class _ClientIO:
    """A handler's socket file with its failures named (2026-10-02): an error reading the request from, or writing the reply to,
    THE BROWSER's connection is _ClientGone. Any other connection error - the server's own call to Polygon or to a compute child
    dropping - is a failure of the server's work and stays one (ITS SILENCE IS ITS END TOO, where the listener waits only so long: a timeout, and TLS's
    own errors, are the connection's) (it used to be swallowed as "the peer hung up": no reply, no trace)."""

    def __init__(self, f):
        self._f = f
        self.sent = 0                                # bytes written to the browser (the wire log's count)

    def _call(self, name, *a):
        try:
            return getattr(self._f, name)(*a)
        except (ConnectionError, TimeoutError, ssl.SSLError) as ex:
            raise _ClientGone("%s: %s" % (type(ex).__name__, ex)) from ex

    def write(self, b):
        n = self._call("write", b)
        self.sent += len(b)
        return n

    def flush(self):
        return self._call("flush")

    def read(self, *a):
        return self._call("read", *a)

    def readline(self, *a):
        return self._call("readline", *a)

    def __getattr__(self, k):
        return getattr(self._f, k)


def _wire(msg):
    """THE WIRE LOG (2026-10-02, the verify instance only - the gate's suite target): one line per request and per connection's end,
    so an intermittent \"Failed to fetch\" in the suite names its mechanism - did the request arrive, how long did it take, who
    closed the connection. A REQUEST'S TIME BEGINS AT ITS ARRIVAL: on a kept connection the wait for the next request is the page's
    silence, not the request's work - read as one number, a page that asked nothing for a minute read as a request that took a minute
    and a server that answered nothing; the line says the request's own time and, apart, the idle wait before it."""
    sys.stderr.write("%s.%03d [wire] %s\n" % (time.strftime("%H:%M:%S"), int(time.time() * 1000) % 1000, msg))
    sys.stderr.flush()


def _data_version():
    """THE DATA'S VERSION a candle reply was read from (2026-10-30): the dataset's mtime - a refresh's tail belongs to its head only while
    both are of one version; a version that moved means the world changed under the page, which then asks the whole stretch again."""
    import dataset_query
    return str(dataset_query._load()["mtime"])   # one string: the page compares a tail's version to its head's by value


def _world_holds(res):
    """How far the world holds the candles of a size, epoch ms: a page's tail asks from there, what the world holds moving only with the data's version (world.laid_through)."""
    import dataset_query
    import world
    return world.laid_through(dataset_query._load(), res) // 1_000_000


def _group_of(q):
    """A GROUP FROM ITS ADDRESS (2026-10-08: model the world, then make wrong impossible): recipe= (library/selection.py,
    url-safe base64 of its JSON) - the server computes its members as of its date's close and its dates; the page never hands over names.
    The line prices the members' own closes (set "full": the basket is those names, whatever index they were in that day)."""
    import selection as _sel
    import dataset_query
    r = _sel.decode((q.get("recipe") or [""])[0])
    return {"recipe": r, "tickers": _sel.members(r), "set": "full", "floor": dataset_query.FLOOR, "avg": _group_avg(q),
            "born": _sel.born(r), "bought": _sel.bought(r), "chosen": _sel.chosen(r)}   # moments (ns): born - it exists; bought - the start of the candle it is bought at the open of; chosen - the end of the last candle it is chosen from


def _struct(q, kind, eth, res="sres", win="swin", b="sb", cad="cad"):
    """THE STRUCTURE A REQUEST NAMES (step 3): a set (kind, floor) at a size over a window (a size) ending at a moment (epoch ms) - the
    clustering's window, from the query's fields `res`, `win`, `b` (named by the caller: /world's own, /gderive's s-prefixed beside
    its measure window). Refused naming what is missing."""
    import comove as _cmv
    g1 = lambda k, d=None: (q.get(k) or [d])[0]
    if not g1(win) or not g1(b) or not g1(res):
        raise ValueError("a structure is a set at a size over a window ending at a moment: %s=<size>&%s=<size>&%s=<epoch ms>" % (res, win, b))
    return _cmv.Struct(kind, float(g1("floor") or "50000000"), g1(res), g1(win), int(g1(b)) * 1_000_000, eth, cad=(g1(cad) or None))   # THE CLUSTERING IN FORCE AT A MOMENT (2026-10-30): cad=<size> - the tree re-formed at the close of each slot of that size


def _laid(res, a, b, eth):
    """What a derive reply says about the stretch it ran over: a, b (epoch ms), slots (the candles of `res` inside it, by the cut), and
    the trading days its ends lie in as labels for a person (from, to)."""
    import exchange_time as _XT
    import candles as _candles
    cal = _XT.Calendar.xnys()
    parts, pool = _candles.parts_of_eth(eth)
    import candles_archive as _arc
    return {"laid": {"a": a // 1_000_000, "b": b // 1_000_000, "slots": _XT.count(cal, a, b, res, parts, pool), "again": _arc.FEED_LEN // 1_000_000}, "from": _XT.wall(a)[:10], "to": _XT.wall(b - 1)[:10]}   # again: how long (ms) before the feed may hold a newer candle - the page's cue to ask a live frame again


def _stretch(q, res, eth):
    """THE STRETCH A MEASURE IS ASKED OVER (the world program's step 2, 2026-10-13): /derive?b=<epoch ms>&win=<signed size>, or &a=<epoch
    ms>&b=<epoch ms>. `win` is the calendar's own unit laid by the one cut from b: "-1M" the month before b (the stretch [a, b), judged as
    of b); "+1M" the month after it (the stretch [b, b'), judged as of its end). -> (a, b) in nanoseconds."""
    import exchange_time as _XT
    import candles as _candles
    g1 = lambda k, d=None: (q.get(k) or [d])[0]
    if g1("b") in (None, ""):
        raise ValueError("a measure is asked as of a moment: b=<epoch ms>")
    cal = _XT.Calendar.xnys()
    parts, pool = _candles.parts_of_eth(eth)
    thr = g1("through")
    if thr not in (None, "") and (g1("a") not in (None, "") or not (g1("win") or "").startswith("+")):
        raise ValueError("through=<epoch ms> is a forward window's (win=+n): the moment its stretch is read through")
    b = _candles.known_by(int(g1("b")) * 1_000_000)[0]                # AS FAR AS THE DATA REACHES BY THE CURSOR (2026-11-01, the live tile numbers): a measure as of a moment is the measure as of the market's data's reach by it - the window's newest candle the newest anything is known of, never one nothing of which has come (the feed trails the market); the reply's laid end says it
    if g1("a") not in (None, ""):
        return int(g1("a")) * 1_000_000, b
    win = g1("win") or ""
    if win.lstrip("-") == "all":                                        # THE LIFELONG WINDOW (2026-10-30): every candle of the size known at b - from the first candle of the size at or after the data's first moment (comove.Struct's own rule)
        import dataset_query as _dq
        first_ns = int(_dq._load()["matrix"]["starts"][0])
        bf = _XT.begun_from(cal, first_ns, res, parts, pool)
        return (int(bf[0]) if bf is not None else first_ns), b
    if not win or win[0] not in "+-" or not win[1:].isdigit() or int(win[1:]) < 1:
        raise ValueError("A WINDOW IS A COUNT OF CANDLES of the candle size (2026-10-14), or all - every candle known at b (2026-10-30): win=-21 (the 21 candles ending at b, the one holding b as it stands there) or win=+21 (the next 21 whole candles) - got %r" % win)
    n = int(win[1:])
    if win[0] == "-":
        return _XT.back(cal, b, n, res, parts, pool), b
    e = _XT.forward(cal, b, n, res, parts, pool)
    if thr not in (None, ""):                                           # A FORWARD WINDOW READ THROUGH A MOMENT: what the data reaches by that moment ends it - the candle under way read so far; the ask names the moment, so a reply read through another moment is another reply
        e = min(e, _candles.known_by(int(thr) * 1_000_000)[0])
        if e <= b:
            raise ValueError("the window after %s begins where the data does not reach by the moment it is read through" % _XT.wall(b))
    return b, e


_SP = {}                                                 # the dataset version -> the ids ever in the S&P set (the dice deal from them)


def _sp_names(ds):
    """The ids ever in the S&P 500 set in this world (world.members_of: on any kept day), kept per dataset version."""
    import world as _world
    import dataset_query as _dq
    key = ds["mtime"]
    hit = _SP.get(key)
    if hit is None:
        inside = _world.members_of(ds, "sp500", _dq.FLOOR).any(axis=1)
        hit = [m["t"] for i, m in enumerate(ds["recs"]) if inside[i]]
        _SP.clear(); _SP[key] = hit
    return hit


def _group_avg(q):
    """A group's averaging on its series address (avg=, 2026-11-02 one of three - group_line.AVGS): rebal (rebalanced at each candle of the
    size it was chosen from, the default address), members (rebalanced when its members change) or hold (bought and held). Anything else
    is refused by name."""
    import group_line as _gl_
    return _gl_.check_avg((q.get("avg") or ["rebal"])[0])


# ---- A PAGE STAYS ON THE RELEASE THAT SERVED IT (2026-11-10) ------------------------------------------------------------------------------
# A page is the version of the page files it was loaded with (page_id), and it names that version on each ask (PAGE_HEADER, or PAGE_QUERY where
# no header can ride). Several releases run at once (library/releases.py: the supervisor's set): the one answering holds the user's port,
# and each that has left it lives while a page it served is open. THE DOOR (Handler._door): this release's own page or no page (a machine's ask,
# a probe's, a warm's) is served here; a read from a page another release serves is answered by that release, forwarded verbatim; a write from
# another page, or a page no release serves any more, is 409 and the page reloads at its first rest. Every reply names the version of the page
# the release answering serves (X-Orchard-Page-Current), so a page knows when it is no longer the current one.
PAGE_HEADER = "X-Orchard-Page"
PAGE_QUERY = "orchard_page"                    # the page's version where no header can ride: its life's stream (an EventSource) and its own scripts' addresses
LIFE_BEAT_S = 15.0                             # a life's stream says it stands this often: a page that closed is seen at once (its connection ends), one that vanished (a machine asleep) at the next write
_OWN_SCRIPT = re.compile(r'(<script\s+src=")([^":/?#]+\.js)(")')   # a script of the page's own: a file beside it, no scheme, no folder
_PAGE_SEEN = Memo(cap=8)
_RELEASES_SEEN = Memo(cap=2)


def _page_files():
    """The page's files: index.html and each script of its own it loads, in that order (read again when index.html moves)."""
    index = HERE / "index.html"
    st = index.stat()
    key = ("files", st.st_mtime_ns, st.st_size)
    files = _PAGE_SEEN.get(key)
    if files is None:
        names = [m.group(2) for m in _OWN_SCRIPT.finditer(index.read_text(encoding="utf-8"))]
        files = _PAGE_SEEN.put(key, [index] + [HERE / n for n in dict.fromkeys(names)])
    return files


def _page_hash(index_bytes, files):
    """The version of a page: its index's bytes and each of its own scripts' (a script it names that is not there is part of what it is)."""
    import hashlib
    h = hashlib.blake2b(digest_size=8)
    h.update(b"index.html\0" + index_bytes + b"\0")
    for f in files[1:]:
        try:
            data = f.read_bytes()
        except FileNotFoundError:
            data = None
        h.update(f.name.encode("utf-8") + b"\0" + (b"\1absent" if data is None else data) + b"\0")
    return h.hexdigest()


def page_id():
    """THE PAGE'S VERSION: the hash of the page files' bytes as they stand - derived from the files, named by nothing else. Two releases whose page
    files are the same bytes serve one version of the page. Hashed again only when a file's time or size moves."""
    files = _page_files()
    seen = []
    for f in files:
        try:
            st = f.stat()
            seen.append((f.name, st.st_mtime_ns, st.st_size))
        except FileNotFoundError:
            seen.append((f.name, None, None))
    key = ("id",) + tuple(seen)
    hit = _PAGE_SEEN.get(key)
    if hit is None:
        hit = _PAGE_SEEN.put(key, _page_hash(files[0].read_bytes(), files))
    return hit


def _answers(who):
    """What answers `who`, as the tables state it: every ask by its method and its route ("GET /saved", "POST /saved"). What the page served to that asker is told."""
    return ["%s %s" % (method, route) for method, table in (("GET", {**MET_FIRST, **READS}), ("POST", WRITES)) for route, r in table.items() if who in r.askers]


def _stamped_page(who):
    """index.html as a page loads it: its version in a meta tag (orchard-page) and on each of its own scripts' addresses, so the scripts come from
    the release that served the page whatever lands between the two. The version is hashed from the very bytes served. Beside it what answers `who`
    asked for the page (orchard-answers): the page holds the controls whose asks are answered, and no other."""
    raw = (HERE / "index.html").read_bytes()
    pid = _page_hash(raw, _page_files())
    html = _OWN_SCRIPT.sub(lambda m: "%s%s?%s=%s%s" % (m.group(1), m.group(2), PAGE_QUERY, pid, m.group(3)), raw.decode("utf-8"))
    low = html.lower()
    at = low.find(">", low.find("<meta charset")) + 1 if "<meta charset" in low else 0
    return (html[:at] + '<meta name="orchard-page" content="%s"><meta name="orchard-answers" content="%s">' % (pid, ", ".join(_answers(who))) + html[at:]).encode("utf-8")


def _releases():
    """The machine's releases (library/releases.py), read again when the file moves; {} when no supervisor wrote one."""
    import releases as _rl
    p = _rl.path()
    try:
        mt = fileio.stat(p).st_mtime_ns
    except FileNotFoundError:
        return {}
    hit = _RELEASES_SEEN.get(mt)
    if hit is None:
        hit = _RELEASES_SEEN.put(mt, _rl.read(p))
    return hit


def _listed():
    """The releases, while this server is one of them (its port listed); {} for a server that is none: a dev or proving instance, a lone one."""
    rel = _releases().get("releases") or {}
    return rel if str(PORT) in rel else {}


def _current_page():
    """The version of the page the release answering serves: the current release's, or this server's own when it is no release of the machine's."""
    r = _releases()
    cur = _listed().get(str(r.get("current")))
    return cur["page"] if cur and cur.get("page") else page_id()


def _release_of(page):
    """The port of the release that serves pages of version `page`: the current one when it does, else the newest listed that does; None when none does."""
    rel = _listed()
    cur = _releases().get("current")
    if (rel.get(str(cur)) or {}).get("page") == page:
        return int(cur)
    found = sorted((v.get("at") or "", k) for k, v in rel.items() if v.get("page") == page)
    return int(found[-1][1]) if found else None


_LIVES_HERE = [0]                              # the lives of pages of this release's own version: each one's stream that reaches here, held here or relayed by the release answering
_LIVES_LOCK = Lock()
_HELD = {}                                     # the life streams this process holds on a page's own connection (its own lives or relayed ones): what a server leaving the port tells to move
_HELD_LOCK = Lock()


class _Held:
    """A life's stream on a page's own connection, written by its thread, by a server leaving the port (move) and by a listener that shuts (over).
    `signed`: whether the one who opened it may still be here (Handler._still_signed)."""

    def __init__(self, wfile, signed):
        self.wfile, self.signed, self.lock, self.moved = wfile, signed, Lock(), False
        with _HELD_LOCK:
            _HELD[id(self)] = self
        if _LEAVING.is_set():
            self.move()

    def write(self, data):
        with self.lock:
            self.wfile.write(data)
            self.wfile.flush()

    def move(self):
        """THE PAGE MOVES ITS LIFE: this server has left the port, so the page opens its next life through the release answering (which relays it
        to the release the page lives on) and then lets this one go - the page's release never sees its lives at none between the two."""
        with self.lock:
            if self.moved:
                return
            self.moved = True
            try:
                self.wfile.write(b"event: move\ndata: {}\n\n")
                self.wfile.flush()
            except OSError:
                pass

    def over(self):
        """Whether the session this life was opened under has ended - and then the page is told so, its life's last word, and leaves."""
        if self.signed():
            return False
        try:
            self.write(b"event: signed-out\ndata: {}\n\n")
        except OSError:
            pass
        return True

    def drop(self):
        with _HELD_LOCK:
            _HELD.pop(id(self), None)


class Handler(asker.Own, http.server.SimpleHTTPRequestHandler):    # asker.Own: who asks is judged at parse_request, before any route of this file sees the request
    protocol_version = "HTTP/1.1"   # KEPT CONNECTIONS (2026-10-02): the browser reuses a few connections; under HTTP/1.0 it opened one per request (~2,350 a suite run) and Windows refuses some of Chrome's new connections (10055 / 10061) - the request on it was a "Failed to fetch"

    def handle(self):
        """One connection: its requests, then the wire log says how it ended (verify instance only)."""
        if not _VERIFY:
            return super().handle()
        self._nreq = 0; self._eof = False; t0 = time.time()
        try:
            super().handle()
        except _ClientGone as ex:
            _wire("conn %s: the browser went away mid-request after %d requests (%s)" % (self.client_address[1], self._nreq, ex))
            raise
        _wire("conn %s ended after %d requests, %.1f s: %s" % (self.client_address[1], self._nreq, time.time() - t0,
              "the browser closed it (end of file)" if self._eof else "closed after the last request - its line says why"))

    def parse_request(self):
        self._arrived = time.perf_counter()                            # the request line is in: its arrival (the wire log's time begins here)
        ok = super().parse_request()
        if not ok:                                                     # a request the door refused, or one that could not be read: no ask of anyone's - never recorded, timed or counted as the user's
            return ok
        self._ask0 = (time.perf_counter(), time.thread_time())        # the ask begins here: a kept connection's wait for its next request is no ask's
        self._ask_waits = {}
        self._ask_cancelled, self._ask_stopped = False, None     # whether the ask ended cancelled in this process, and its work's stop after the cancel (ms; _get)
        self._ask_cancelled_at = None
        self._ask_child = None
        self._ask_code = None
        self._answered_by = None
        if self.asker == asker.SIGNED_IN and isinstance(self.server, _SignInServer):
            self.server.known(self.connection)
        self.server.conns[self.connection] = True                     # an ask in flight on this connection: a server leaving the port waits for it
        if ok and self.command == "GET" and self.asker == asker.OWN and not self.headers.get(asker.HOP) and not _machine(self.headers) and not self.path.startswith(_RECENT_NOT) and self._foreign() is None:   # what the user asked of this release, never what a warm did nor a page of another version (the next warm asks this code's own)
            _RECENT.append((time.time(), re.sub(r"[?&]job=[^&]*", lambda m: "?" if m.group(0)[0] == "?" else "", self.path)))
            if self.headers.get("X-Page-Open"):
                from urllib.parse import urlparse as _upo, parse_qs as _pqo
                _open_note((_pqo(_upo(self.path).query).get("job") or [""])[0], self.path)
        sent = self.headers.get(asker.HOP) if ok else None         # the worker's moment of forwarding it: the time it stood queued before this process's thread began
        self._ask_queued = max(0.0, time.time() - float(sent)) if sent else 0.0
        self._ask_at, self._ask_split = time.time(), None
        if ok:
            _ASKS[threading.get_ident()] = dict(ask_named(self.path), at=self._ask_at)
        return ok

    def askers(self):
        """WHO THE ROUTE OF THIS REQUEST ANSWERS, as its table states it: a read's, a write's, what is met before them; a path that is no route is
        a file, judged as the file it is (_file_askers); any other ask is this computer's alone."""
        route = self.path.split("?", 1)[0]
        if self.command == "GET":
            stated = MET_FIRST.get(route) or READS.get(route) or WRITES.get(route)
            return stated.askers if stated is not None else self._file_askers()
        if self.command == "POST" and route in WRITES:
            return WRITES[route].askers
        return self._file_askers() if self.command == "HEAD" else asker.THIS_COMPUTER

    def _file_askers(self):
        """WHO THE FILE THIS PATH NAMES IS SERVED TO: a script the page loads, whoever the page is served to; any other file beside this one - the
        code, the page's own file without its version - this computer alone."""
        here = os.path.normcase(os.path.abspath(self.translate_path(self.path)))
        return asker.A_DEVICE_TOO if here in {os.path.normcase(os.path.abspath(f)) for f in _page_files()[1:]} else asker.THIS_COMPUTER

    def send_head(self):
        """THE ONE PLACE A FILE IS OPENED, by GET and by HEAD: a route that answers with a file (the folder's page, asked with a query) is
        judged as that file too."""
        if self.asker not in self._file_askers():
            self._refuse(asker.REFUSALS["route"])
            return None
        return super().send_head()

    def _refusal(self, got):
        """A page's ask passed on by a release that says no word for it (one older than the word, answering again after a landing was taken back) is
        told to reload, as any page whose release does not answer: it comes back from the release answering. ONE WHO HAS NOT SIGNED IN is not
        told what there is: the page opened is the sign-in, anything else is 401; a device that has, opening the sign-in, is at the app. Any other
        refusal is the door's own."""
        if got.rule == "route" and self.asker in (asker.STRANGER, asker.SIGNED_IN):
            route = self.path.split("?", 1)[0]
            at = {(asker.STRANGER, "/"): "/sign-in", (asker.STRANGER, "/index.html"): "/sign-in", (asker.SIGNED_IN, "/sign-in"): "/"}.get((self.asker, route)) if self.command == "GET" else None
            if at is not None:
                self._go(at)
                return
            if self.asker == asker.STRANGER:
                self.close_connection = True                           # its body, if any, is never read as a next request
                self._reply(json.dumps({"error": "sign in first"}).encode(), code=401)
                return
        page = self._asked_page() if got.rule == "hop" else None
        if page is None:
            super()._refusal(got)
            return
        self.close_connection = True                                   # its body, if any, is never read as a next request
        self._reload(page)

    def handle_one_request(self):
        self._ask0 = None
        try:
            return self._one_request()
        finally:
            self.server.conns[self.connection] = False                                                      # THE ASK'S OWN TIME (2026-11-03, the machine's map): over SLOW_ASK_S it says, in the log of the process that served it, its wall time and its thread's CPU; the rest is waiting (a lock, the GIL, a disk, a child it asked). A proxy's line and its child's are two lines for one ask
            if self._ask0 is not None:
                self._ask_said()

    def _ask_said(self):
        """THE ASK'S TIME, SPLIT (2026-11-04; the standard, three seconds): wall = queued before this process's thread
        began + blocked on named locks and on the child it was forwarded to + running (its thread's CPU) + the rest: the interpreter's lock
        or the disk, with what else this process was serving at its end."""
        wall = time.perf_counter() - self._ask0[0] + self._ask_queued
        cpu = time.thread_time() - self._ask0[1]
        me, now = threading.get_ident(), time.time()
        fwd = bool(_ASKS.get(me, {}).get("fwd"))
        beside_s, beside_of = _beside(self._ask_at, now, me)
        _ASKS.pop(me, None)
        path = getattr(self, "path", "") or ""
        named = ask_named(path)
        _SPANS.append((self._ask_at, now, fwd, named["path"]))
        cancelled, stopped = self._ask_ended()
        _ASKS_DONE.append(dict(named, wall=round(wall, 3), cancelled=cancelled, stopped_ms=stopped))
        machine = _machine(self.headers)
        waited = wall if self._ask_cancelled_at is None else max(0.0, min(wall, wall - (time.time() - self._ask_cancelled_at)))   # THE USER'S WAIT ENDS AT THE CANCEL (2026-11-07): an ask the page cancelled was waited for up to the cancel, never past it, however long the work ran on
        waited = _counted_wait(waited, self._ask_waits)
        if not machine and not self.headers.get(asker.HOP) and not path.startswith(_RECENT_NOT):
            code = self._answered_by or _CODE_COMMIT                  # the release that answered it: this one, or the one a page of another version was routed to (its minutes are its own)
            _slo_note(waited, named, code)
            _ask_record(dict(named, at=round(self._ask_at, 3), code=code[:12], **{"for": self.asker}, wall=round(wall, 3), waited=round(waited, 3),
                             queued=round(self._ask_queued, 3), cpu=round(cpu, 3), blocked={k: round(v, 3) for k, v in self._ask_waits.items()},
                             beside=round(beside_s, 3), beside_of=beside_of, child=self._ask_split, cancelled=cancelled, stopped_ms=stopped))
        if wall < SLOW_ASK_S:
            return
        blocked = sum(self._ask_waits.values())
        names = ", ".join("%s %.1f" % (k, v) for k, v in sorted(self._ask_waits.items(), key=lambda kv: -kv[1]))
        rest = max(0.0, wall - self._ask_queued - blocked - cpu)
        beside = [a["path"] for a in list(_ASKS.values())][:4] if rest >= SLOW_ASK_S else []
        sys.stderr.write("%s [ask] pid %d %s %s (work %s) wall %.1f s cpu %.1f s queued %.1f s blocked %.1f s%s rest %.1f s%s%s%s%s\n" % (
            time.strftime("%Y-%m-%d %H:%M:%S"), os.getpid(), self.command, named["path"], named["work"], wall, cpu, self._ask_queued, blocked, " (%s)" % names if names else "", rest,
            " beside %s" % beside if beside else "", (" ended cancelled, its work stopped %s ms after the cancel" % stopped) if cancelled else "", " by the machine" if machine else "",
            " OVER %.0f s" % ASK_STANDARD_S if wall > ASK_STANDARD_S else ""))   # the line whole: its OVER ends it, before its newline
        sys.stderr.flush()

    def _ask_ended(self):
        """HOW THE ASK ENDED (2026-12-16): (whether it ended cancelled - its reply {"aborted"} - and how long after its cancel its work stopped, ms,
        or None when the cancel's moment is not known) - this process's own, or the child's for an ask forwarded to one (its X-Ask-Split)."""
        if self._ask_cancelled:
            return True, self._ask_stopped
        c = self._ask_split or {}
        return bool(c.get("cancelled")), c.get("stopped_ms")

    def _one_request(self):
        if not _VERIFY:
            return super().handle_one_request()
        self._code = None; self._why_close = None; self._said = None; self._arrived = None; t0 = time.perf_counter(); sent0 = self.wfile.sent
        super().handle_one_request()
        if not self.raw_requestline:
            self._eof = True
            return
        self._nreq += 1
        came = self._arrived if self._arrived is not None else t0          # a request refused before it was parsed (a line too long) is timed from the wait's start
        idle = came - t0                                                 # the connection kept idle before this request arrived: the page's silence, said apart
        _wire("conn %s #%d %s %s -> %s %dB %.0fms%s%s%s" % (self.client_address[1], self._nreq, self.command, ask_named(self.path)["path"], self._code,
              self.wfile.sent - sent0, (time.perf_counter() - came) * 1000, (" after %.1f s idle" % idle) if idle >= 1.0 else "",
              (" SAID %s" % self._said) if self._said else "",                 # a refusal's own words (a 400 or a 500): the log is where a red gate is read
              (" CLOSE (%s)" % (self._why_close or "asked by the request: Connection: %s" % (self.headers.get("Connection") if self.headers else "?"))) if self.close_connection else ""))

    def send_response(self, code, message=None):
        self._code = code
        super().send_response(code, message)

    def setup(self):
        super().setup()
        self.rfile, self.wfile = _ClientIO(self.rfile), _ClientIO(self.wfile)   # the browser's connection, its failures named _ClientGone
        self._replied = False

    def _failed(self, ex):
        """A FAILURE OF THE SERVER'S OWN WORK IS NEVER SILENT (2026-10-02): an exception no endpoint answered - an outbound call's
        connection error included - is written to the server's log with its traceback and answered 500 with its name; if the reply
        had already begun, the connection is closed instead (a second reply would corrupt it)."""
        import traceback
        sys.stderr.write("%s %s %s FAILED\n%s" % (time.strftime("%Y-%m-%d %H:%M:%S"), self.command, ask_named(self.path)["path"], traceback.format_exc()))
        sys.stderr.flush()
        if self._replied:
            self.close_connection = True
            self._why_close = "a failure after the reply began: %s" % type(ex).__name__
            return
        try:
            self._error(ex)
        except _ClientGone as gone:
            self.close_connection = True
            self._why_close = "the browser went away while the 500 was written: %s" % gone

    def _yielded(self):
        """AN INSTANCE THAT YIELDS STARTS NO WORK WHILE THE SUPERVISOR RUNS A GATE, A LANDING OR THE NIGHTLY (supervisor_doing.yields: a research
        bench, and the instance a judgment asks): a read is answered at once in the server's own way of saying not yet - its words and
        transient, which the page's one way to ask (askServer, app/core.js) holds wherever the ask was made, its start's included, says in
        the page's one line and asks again by itself, and proving.ask waits on, said - never a silent hang. A file the page is made of is never work, and is served. A write (POST) is made: it is not work, and a write
        is never sent again. WHAT THIS CANNOT PREVENT: work that started before the run began runs on to its end. -> whether it answered."""
        d = _sd.yields.held()
        if d is None or os.path.isfile(self.translate_path(self.path)):
            return False
        self._error(Passing("waiting: %s - this research bench starts no work while one runs, and asks again by itself" % d.said), code=503,
                    waiting={"word": d.word, "what": d.what, "sha": d.sha, "since": d.since})
        return True

    def _no_dataset(self, e):
        """No dataset on disk yet (a cold machine mid-setup, or a failed build): answer 503 + the DERIVED status, its note - the data's own words
        (how far the work has come is its work list's, which the chip says beside these words) - said in the reply's words, born of the moment: the page's one way to ask holds its asks, says
        these words in its one line each time it asks again, and its start goes on by itself once the dataset lands; never a 500 traceback.
        WHERE THE MAKING WAITS ON A PERSON (refresh.waits_on_person: a setting it needs not given, asked now), that is the reason, in the
        settings' own sentence and nothing else - person, still of the moment (asked again, so the page goes on once it is given) - never the
        world's absence it leaves, nor the status's words of it."""
        try:
            st = refresh.reach() if _VERIFY else refresh.served()
        except Exception:
            st = {"state": "unknown"}
        why = refresh.waits_on_person()
        if why is not None:
            self._error(Passing(why, waits_on_person=True), code=503, status=st)
            return
        note = st.get("note") if isinstance(st, dict) else None
        self._error(Passing(f"no dataset yet: {e}" + (f" - {note}" if note else "")), code=503, status=st)   # born of the moment: asked again until the world is there

    def _error(self, e, code=500, **more):
        """THE ONE DOOR AN ERROR LEAVES THE SERVER BY: the exception `e` as the page reads it (_failure: its words whole, and transient when its
        class says it was born of the moment), with what the reply says beside it (`more`), at `code` - 400 where the work stopped at what is not held
        and may not be asked for (asking.NotRead): no failure of the server's, whichever route it came by. No other line of this file writes a reply of
        a server's failure (the rig reads the tree: _one_door_selftest)."""
        if isinstance(e, asking.NotRead):
            code = 400
        self._reply(json.dumps(dict(_failure(e), **more)).encode(), code=code)

    def _reply(self, body, code=200):
        """THE json reply path. Every endpoint used to hand-roll send_response / Content-Type /
        Content-Length / end_headers / write, and they drifted (several 500 replies never sent
        Content-Length). One path now; body is the already-encoded json bytes."""
        if code >= 400:
            self._said = body[:240].decode("utf-8", "replace")
        if code >= 500:                                               # A 500 IS NEVER SILENT (2026-11-03: /backtest's two failures had no line in the log): every endpoint's own answer of failure, in this one path
            sys.stderr.write("%s %s %s ANSWERED %d %s\n" % (time.strftime("%Y-%m-%d %H:%M:%S"), self.command, ask_named(self.path)["path"], code, body[:400].decode("utf-8", "replace")))
            sys.stderr.flush()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _proxy(self, family):
        """Forward this GET to a process of the family's pool (_Pool) verbatim and relay the reply. While it
        computes, THIS process's thread is blocked on I/O — GIL released — so cheap requests
        keep flowing beside any heavy build. Brief connection-refusals are retried (a process
        binds within ~a second of its start)."""
        import urllib.request
        import urllib.error
        from urllib.parse import urlparse as _up, parse_qs as _pq
        path = self.path
        job = (_pq(_up(path).query).get("job") or [None])[0]
        if not job:                                    # A CANCEL REACHES THE WORK: every forwarded ask has a job, the page's or one given here
            job = "ask-%d-%d" % (os.getpid(), next(_ASK_SEQ))
            path += ("&" if "?" in path else "?") + "job=" + job
        if _client_gone(self.connection):              # an ask whose connection is gone is never started
            raise _ClientGone("before it was forwarded")
        work = _work_key(self.path)
        port = _POOL.take(family, work, job)
        try:
            self._proxied(path, port, job)
        finally:
            _POOL.give(port, family, work, job)

    def _proxied(self, path, port, job, page=None, gone=None):
        _ASKS.get(threading.get_ident(), {})["fwd"] = True   # from here it waits on the child and holds nothing of this process (_beside)
        t0 = time.perf_counter()
        watch = _DROPS.watch(self.connection, port, job, self.asker)
        try:
            self._forwarded(path, watch, page, gone)
        finally:
            _DROPS.forget(watch)
            self._ask_waits["the child"] = time.perf_counter() - t0

    def _forwarded(self, path, watch, page=None, gone=None):
        """The ask's trip to the child and its reply's back (_proxy). AN ASK GIVEN UP IS CANCELLED (2026-11-06, the sector map: the wait on the child ended at 600 s with
        'asked again', and the child worked on for an hour beside each new ask - four or five copies of one pass at once): the answer said unreachable, its job is stopped at the child."""
        import urllib.error
        last, sent = None, time.time()
        for _ in range(20 if gone is None else 1):                    # a child binds within a second of its start; a release refusing has gone
            try:
                with _hop(watch.port, path, self.asker, page=page, machine=_machine(self.headers), sent=sent, timeout=None if _family(self.path, "/backtest", "/book", "/indicators") else 600) as r:   # the machine's ask is the machine's in the child's line too
                    self._ask_code = r.headers.get("X-Orchard-Code"), r.headers.get("X-Orchard-Made"), r.headers.get("X-Orchard-Fell")
                    self._ask_split = json.loads(r.headers.get("X-Ask-Split") or "null")
                    self._ask_child = (r.headers.get("X-Ask-Work") or 0, r.headers.get("X-Ask-Ended") or time.time())   # A RUN'S LENGTH IS ITS OWN (2026-11-03: the leader's run ended 'compute child unreachable: timed out' at 600 s, its count still moving): the pane counts it and the ask is cancelled by its job; a child that died closes the connection at once
                    body = r.read()
                    _DROPS.forget(watch)                 # THE CHILD HAS ANSWERED (2026-11-10): from here a closed connection is the page done reading, never an ask to cancel - a cancel sent after the reply ran beside the child's next ask
                    self.send_response(r.status)
                    self.send_header("Content-Type", r.headers.get("Content-Type") or "application/json")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                    return
            except urllib.error.HTTPError as e:            # a real reply with an error status: relay it verbatim
                self._ask_code = e.headers.get("X-Orchard-Code"), e.headers.get("X-Orchard-Made"), e.headers.get("X-Orchard-Fell")
                self._ask_split = json.loads(e.headers.get("X-Ask-Split") or "null")
                self._ask_child = (e.headers.get("X-Ask-Work") or 0, e.headers.get("X-Ask-Ended") or time.time())
                body = e.read()
                _DROPS.forget(watch)
                self.send_response(e.code)
                self.send_header("Content-Type", e.headers.get("Content-Type") or "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return
            except urllib.error.URLError as e:
                last = e
                if not isinstance(getattr(e, "reason", None), ConnectionRefusedError):
                    break                                  # not "child still booting" — a real transport failure, said plainly below
                time.sleep(0.15)
            except (ConnectionError, TimeoutError) as e:
                last = e
                break
            except _NotHeard as e:
                last = e
                break
        if gone is not None and (isinstance(last, _NotHeard) or isinstance(getattr(last, "reason", None), ConnectionRefusedError)):
            gone()                                         # the release that served the page has gone, or cannot answer this asker: the page reloads at its first rest
            return
        _Drops._cancel(watch)
        self._error(Passing(f"compute child unreachable: {last}"), code=502)   # says nothing of the ask: it is asked again (2026-11-03: a failed window stayed failed until a reload)

    def _asked_page(self):
        """The version of the page that asked: its header, or the query where no header can ride; None for an ask no page made."""
        got = self.headers.get(PAGE_HEADER)
        if got:
            return got
        from urllib.parse import urlparse as _up, parse_qs as _pq
        return (_pq(_up(self.path).query).get(PAGE_QUERY) or [None])[0]

    def _foreign(self):
        """The version of a page this release does not serve, or None: its own page, or no page."""
        page = self._asked_page()
        return page if page and page != page_id() else None

    def _door(self):
        """THE DOOR: a page's ask is answered by the release that served the page (see the section above). -> True when the door answered it.
        Where a write goes is its own (WRITES): what a page says of itself - its ring frames, its goodbye - is no ask of the code: the release
        answering takes it, whatever the page's version (a frame refused would reload a page the user is looking at); a cancel goes to the
        page's release, where its work runs; a write of the store from another version's page is never made."""
        page = self._foreign()
        made = WRITES.get(self.path.split("?", 1)[0])
        goes = made.goes if made is not None and self.command == "POST" else PAGES_RELEASE   # a read goes to the page's release; a write where WRITES says
        if page is None or goes == ANSWERING:
            return False
        port = None if goes == CURRENT or self.headers.get(asker.HOP) else _release_of(page)   # no write of the store from another version's page, and never a second hop
        if port is None or port == PORT:
            self._reload(page)
        elif self.command != "POST":
            self._routed(port, page)
        else:
            self._routed_write(port, page)
        return True

    def _routed_write(self, port, page):
        """A write a page of another version makes of its own release (WRITES: PAGES_RELEASE - a cancel of the work that release runs for it):
        forwarded to it as it came, a POST, its reply relayed; a release that has gone is the page's reload."""
        import urllib.error
        self._answered_by = (_listed().get(str(port)) or {}).get("sha")
        try:
            with _hop(port, self.path, self.asker, body=self._body, page=page, timeout=10) as r:
                code, ctype, body = r.status, r.headers.get("Content-Type"), r.read()
        except urllib.error.HTTPError as e:
            code, ctype, body = e.code, e.headers.get("Content-Type"), e.read()
        except _NotHeard:
            self._reload(page)                                     # the release cannot answer this asker: the page writes from the current one
            return
        except urllib.error.URLError as e:
            if isinstance(getattr(e, "reason", None), ConnectionRefusedError):
                self._reload(page)                                 # the release has gone
                return
            self._error(Passing("the page's release did not take the write: %s" % e), code=502)
            return
        self.send_response(code)
        self.send_header("Content-Type", ctype or "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _not_by_get(self):
        """A GET CHANGES NOTHING (2026-12-20): a write's route that has no read of its own (WRITES), asked by GET, is answered 405 - POST alone -
        before any other line of do_GET reads it: no heartbeat, no door, no route."""
        route = self.path.split("?", 1)[0]
        body = json.dumps({"error": "%s changes something, and a change is asked by POST alone" % route}).encode()
        self._said = body[:240].decode("utf-8", "replace")
        self.send_response(405)
        self.send_header("Allow", "POST")
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _reload(self, page):
        self._reply(json.dumps({"reload": True, "page": page, "current": _current_page()}).encode(), code=409)

    def _routed(self, port, page):
        """A read from a page another release serves: forwarded to it verbatim, as a pool's ask is (its job given, a page that drops it cancels it
        there), its reply relayed naming its code; a release that has gone is the page's reload."""
        from urllib.parse import urlparse as _up, parse_qs as _pq
        path = self.path
        job = (_pq(_up(path).query).get("job") or [None])[0]
        if not job:
            job = "ask-%d-%d" % (os.getpid(), next(_ASK_SEQ))
            path += ("&" if "?" in path else "?") + "job=" + job
        self._answered_by = (_listed().get(str(port)) or {}).get("sha")
        self._proxied(path, port, job, page=page, gone=lambda: self._reload(page))

    def _stream_head(self):
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        self.wfile.flush()

    def _life_door(self):
        """A PAGE'S LIFE (/life?orchard_page=<its version>): no ask - nothing timed, recorded or drained for it; its stream ends with its connection."""
        self._ask0 = None
        _ASKS.pop(threading.get_ident(), None)
        self.close_connection = True
        page = self._foreign()
        try:
            if page is None:
                self._life()
                return
            port = None if self.headers.get(asker.HOP) else _release_of(page)
            if port is None or port == PORT:
                self._reload(page)
            else:
                self._relay_life(port, page)
        except (OSError, _ClientGone):
            pass                                                   # the page went: its life ends here

    def _life(self):
        """A LIFE OF A PAGE OF THIS RELEASE'S OWN VERSION (2026-11-10): one stream (an EventSource) while the page is open,
        counted here wherever its connection came (here, or the release answering relaying it). Once this release has left the port it exits when
        the last ends - with none, at once (_leave_port). The stream says it stands every LIFE_BEAT_S, so a page that went is found at the next write."""
        self._stream_head()
        held = None if self.headers.get(asker.HOP) else _Held(self.wfile, self._still_signed)
        write = held.write if held is not None else (lambda b: (self.wfile.write(b), self.wfile.flush()))
        with _LIVES_LOCK:
            _LIVES_HERE[0] += 1
        try:
            write(b"retry: 1000\n\n")
            while True:
                ready, _w, _x = select.select([self.connection], [], [], LIFE_BEAT_S)   # an EventSource sends nothing after its ask: its connection readable is its end (or a misuse, which ends it too)
                if ready or held is not None and held.over():
                    break
                write(b": stands\n\n")
        finally:
            with _LIVES_LOCK:
                _LIVES_HERE[0] -= 1
            if held is not None:
                held.drop()

    def _still_signed(self):
        """Whether the session this stream was opened under stands still: a sign-out, a new password or its last day ends the stream at its next beat."""
        session = self.server.listener.session
        return session is None or session(self.headers)

    def _relay_life(self, port, page):
        """The life of a page another release serves: its connection came here, so it is held here (told to move if this server leaves the port) and
        relayed from that release, which counts it. Either end closing ends both."""
        import http.client
        try:
            up_sock = socket.create_connection(("127.0.0.1", port))   # its own socket, not a client's: a stream's reply has no length, and the client lets go of a socket whose reply ends with it
        except OSError:
            self._reload(page)                                     # the release has gone
            return
        try:
            try:
                up_sock.sendall(("GET %s HTTP/1.1\r\nHost: 127.0.0.1:%d\r\n%s\r\n" % (self.path, port, "".join("%s: %s\r\n" % kv for kv in {**asker.hop(self.asker, time.time()), PAGE_HEADER: page}.items()))).encode("latin-1"))
                r = http.client.HTTPResponse(up_sock)
                r.begin()
            except (OSError, http.client.HTTPException):
                self._reload(page)
                return
            if not asker.heard(self.asker, r.headers):
                self._reload(page)                                 # the release cannot answer this asker
                return
            if r.status != 200:
                body = r.read()
                self.send_response(r.status)
                self.send_header("Content-Type", r.headers.get("Content-Type") or "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return
            self._stream_head()
            held = _Held(self.wfile, self._still_signed)
            page_conn = self.connection

            def page_gone():                                       # the page's end ends the relay at once, and so the life where it is counted
                try:
                    select.select([page_conn], [], [])
                except (OSError, ValueError):
                    pass
                try:
                    up_sock.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass
            Thread(target=page_gone, name="a relayed life's page", daemon=True).start()
            try:
                while True:
                    line = r.readline()
                    if not line or held.over():
                        break
                    held.write(line)
            finally:
                held.drop()
                r.close()
        finally:
            up_sock.close()

    @contextlib.contextmanager
    def _answering(self, posts=0):
        """ONE REQUEST BEING ANSWERED, read or write (`posts`: 1 for a write). Any request means the browser is alive: the heartbeat refreshed, a
        pending /bye fuse cancelled, and the work in flight counted so the watchdog never exits mid-refresh or mid-fetch (a killed store/dataset
        write must never be cut); writes are counted separately - a reload must never cut one. THE HEARTBEAT IS THIS COMPUTER'S PAGE'S: a device's ask is
        work in flight and nothing more - it keeps no server up and lights or puts out no fuse. WHAT A DEVICE ASKS IS ANSWERED FROM WHAT IS HELD (asking):
        nothing it reads goes on to ask the vendor, the filings service or the refresh for more. THE BROWSER HUNG UP MID-REQUEST (a superseded fetch
        aborted, F5, a closed tab): that ENDS the request, it is not a server error - nobody is left to reply to, so no 500 and no traceback; named
        at the browser's own connection (_ClientIO). Any other failure is the server's own, said (_failed)."""
        own = self.asker == asker.OWN
        with _hb_lock:
            _hb["active"] += 1; _hb["posts"] += posts
            if own:
                _hb["last"] = time.time(); _hb["seen"] = True; _hb["bye"] = None
        try:
            self._replied = False
            with asking.within(own):
                yield
        except _ClientGone as gone:
            self._why_close = "the browser went away mid-request: %s" % gone
            self.close_connection = True
        except Exception as ex:
            self._failed(ex)
        finally:
            with _hb_lock:
                _hb["active"] -= 1; _hb["posts"] -= posts

    def do_GET(self):
        route = self.path.split("?", 1)[0]
        made = WRITES.get(route)
        if made is not None and not made.read:              # A GET CHANGES NOTHING: a write is reached by POST alone (WRITES), so a link on any page can open the app and do nothing else
            self._not_by_get()
            return
        met = MET_FIRST.get(route)
        if met is not None:
            met.make(self)
            return
        with self._answering():
            if self._door():
                return
            self.path = owned_ask(self.path)
            if self._yielded():
                return
            self._get()

    def _ping(self):   # THE PAGE'S HEARTBEAT (see watchdog), and how another process of the machine knows this one
        with self._answering():
            self.send_response(204)
            if self.asker != asker.OWN:                # a device's page learns that the server answers: which folder and which process are this computer's own facts
                self.end_headers()
                return
            self.send_header("X-Orchard", str(HERE))   # identity: WHICH checkout is serving here — a second launch adopts a healthy Orchard-for-this-repo instead of killing it (_adopt_running)
            self.send_header("X-Orchard-Pid", str(os.getpid()))   # the interpreter itself (a venv's python.exe may be a launcher above it): the pool knows a member making a run by it (_Pool.take)
            self.end_headers()

    def do_POST(self):
        with self._answering(posts=1):
            n = self._body_length()
            if n is None:
                return
            self._body = self.rfile.read(n) if n else b""   # a kept connection: the request's body is read before the reply, or it would be taken for the next request; a saved strategy's recipe rides in it
            if self._door():                               # a write from a page of another version goes where WRITES says: to the page's own release, or never made (that page reloads and writes from the current one)
                return
            self.path = owned_ask(self.path)
            made = WRITES.get(self.path.split("?", 1)[0])
            if made is None:                               # a POST is a change, and the changes are WRITES' alone
                self.send_response(404)
                self.send_header("Content-Length", "0")    # a kept connection: every reply states its length
                self.end_headers()
                return
            if self.asker != asker.OWN:
                from urllib.parse import urlparse, parse_qs
                import books as _B
                try:
                    _B.refuse_if_read(made.changes(parse_qs(urlparse(self.path).query)))
                except ValueError as ex:
                    self._reply(json.dumps({"error": str(ex)}).encode(), code=400)
                    return
            made.make(self)

    def _body_length(self):
        """HOW LONG THE BODY OF THIS POST IS, or None when it was refused. A device's is read only as long as it plainly says it is, and no longer than
        one who has signed in (BODY_SIGNED) or has not (BODY_STRANGER) may send: a length left out, said twice or said another way is refused, and the connection with it."""
        if self.server.listener.hops:
            return int(self.headers.get("Content-Length") or 0)
        said = self.headers.get_all("Content-Length") or []
        plain = len(said) == 1 and said[0].isascii() and said[0].isdigit() and len(said[0]) < 12 and self.headers.get("Transfer-Encoding") is None
        if plain and int(said[0]) <= (BODY_STRANGER if self.asker == asker.STRANGER else BODY_SIGNED):
            return int(said[0])
        self.close_connection = True
        self._reply(json.dumps({"error": "the request is too long" if plain else "the request does not say how long it is"}).encode(), code=413 if plain else 411)
        return None

    # ---- a device signs in, and out (library/sign_in.py) ----
    def _sign_in_page(self, said=""):
        """THE ONE PAGE A STRANGER IS GIVEN: a password asked, and what became of the last one."""
        import html
        body = SIGN_IN_PAGE.replace("<!--said-->", "<p role=alert>%s</p>" % html.escape(said) if said else "").encode("utf-8")
        self.send_response(401 if said else 200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Security-Policy", "default-src 'none'; style-src 'unsafe-inline'; form-action 'self'; base-uri 'none'; frame-ancestors 'none'")
        self.send_header("Referrer-Policy", "same-origin")     # none at all would make the browser say its own form comes from nowhere (Origin: null)
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _go(self, where, cookie=None):
        """The browser sent on to `where` by a GET, with the session's cookie when it changes."""
        self.send_response(303)
        self.send_header("Location", where)
        self.send_header("Cache-Control", "no-store")
        if cookie is not None:
            self.send_header("Set-Cookie", cookie)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def _read_sign_in(self):
        with self._answering():
            self._sign_in_page()

    def _write_sign_in(self):
        """A password given: a session's cookie and the app, or the page again saying it did not sign the device in - the same words whatever was wrong,
        and how long until another is heard. The password is in the body alone, and nothing here says it again."""
        from urllib.parse import parse_qs
        try:
            given = (parse_qs(self._body.decode("utf-8"), keep_blank_values=True, max_num_fields=4).get("password") or [""])[0]
        except ValueError:
            given = ""
        stays = int(settings.get("SIGN_IN_DAYS") * sign_in.DAY)
        got = sign_in.sign_in(given, self.client_address[0], stays)
        if got.token is not None:
            self._go("/", sign_in.cookie(got.token, stays))
            return
        n = math.ceil(got.wait / 60)
        again = "" if not n else " Try again in %d minute%s." % (n, "" if n == 1 else "s")
        self._sign_in_page("That did not sign you in." + again)

    def _write_sign_out(self):
        sign_in.sign_out(sign_in.token_of(self.headers))
        self._go("/sign-in", sign_in.cookie("", 0))

    def _landing(self):
        """THE PORT BETWEEN TWO VERSIONS (2026-11-05, app/landing.py; the supervisor's, on this server's own port - from this machine only, as
        every request is: asker.Own's door)."""
        from urllib.parse import urlparse, parse_qs
        q = parse_qs(urlparse(self.path).query)
        do = (q.get("do") or [""])[0]
        if do == "recent":
            hour = time.time() - 3600
            self._reply(json.dumps({"recent": list(dict.fromkeys(p for t, p in list(_RECENT) if t > hour))}).encode(), code=200)
        elif do == "foreground":
            import paths as _pf
            env.stand_as(env.FOREGROUND)                                  # and a child started from now on stands with it
            for _f, _cport in (_POOL.ports() if _POOL is not None else []):
                try:
                    _pf.ask_landing(_cport, "do=foreground")
                except OSError:
                    pass                                                 # a child gone: its restart reads the standing above
            self._reply(json.dumps({"priority": env.priority_class()}).encode(), code=200)
        elif do == "pid":
            self._reply(json.dumps({"pid": os.getpid()}).encode(), code=200)
        elif do == "page":                                               # what this release is, as it says it at its start: the version of the page it serves, and the codes its kept files are made by (a sweep keeps every release's)
            import world as _wd
            with _LIVES_LOCK:
                lives = _LIVES_HERE[0]
            import paths as _pg
            self._reply(json.dumps({"page": page_id(), "pid": os.getpid(), "proc": procs.said(procs.me()), "port": PORT, "commit": _CODE_COMMIT, "codes": {"members": _wd.members_code(), "world": _wd.builder()}, "lives": lives,
                                    "grant": sorted(_pg.grant()), "knows": sorted(_pg.GRANT_WORDS), "locations": {n_: str(f_) for n_, (f_, _w, _k) in _pg.locations().items()}}).encode(), code=200)   # the grant it holds, as it read it at its birth, and the words its code knows: the supervisor that adopts it judges by these (it holds the named words its code knows)
        elif do == "share":
            self._reply(json.dumps({"socket": _FRONT["server"].socket.share(int(q["pid"][0])).hex(), "beside": [_FRONT[k].socket.share(int(q["pid"][0])).hex() for k in list(_FRONT) if k != "server"]}).encode(), code=200)   # the port people open, and every listener held beside it
        elif do == "take":
            taken = _front_open(int(q["port"][0]), bytes.fromhex(self._body.decode("ascii")) if self._body else None)
            self._reply(json.dumps({"taken": taken}).encode(), code=200)
        elif do == "take-beside":
            self._reply(json.dumps({"taken": _sign_in_taken(bytes.fromhex(self._body.decode("ascii")))}).encode(), code=200)
        elif do == "leave":
            self._reply(b"{}", code=200)
            Thread(target=_leave_port, name="leaving the port", daemon=True).start()
        else:
            self._reply(json.dumps({"error": "do=recent, foreground, pid, page, share, take, take-beside or leave"}).encode(), code=400)

    def _write_ring_video(self):   # THE VIDEO RING (2026-10-28): a screen segment the machine's recorder posts (app/ring_capture.py) - MP4 in the body - kept under the machine's ring (library/ring.py video_write); ?machine=<name>&name=<start ms>-<length ms>.mp4
        from urllib.parse import urlparse, parse_qs
        import ring as _ring
        q = {k: v[0] for k, v in parse_qs(urlparse(self.path).query).items()}
        try:
            name = _ring.video_write(q.get("machine", ""), q.get("name", ""), self._body, ip=self.client_address[0])
            self._reply(json.dumps({"name": name}).encode(), code=200)
        except ValueError as ex:
            self._reply(json.dumps({"error": str(ex)}).encode(), code=400)

    def _write_ring(self):   # THE RING (2026-10-27): a frame the page recorded of itself - gzipped JSON in the body - kept under this instance's state for its browser (library/ring.py); ?browser=<id>&page=<id>
        from urllib.parse import urlparse, parse_qs
        import ring as _ring
        q = {k: v[0] for k, v in parse_qs(urlparse(self.path).query).items()}
        _life_named(q.get("browser", ""), q.get("page", ""))
        try:
            name = _ring.write(q.get("browser", ""), self._body, page=q.get("page", ""), ua=self.headers.get("User-Agent") or "", ip=self.client_address[0])
            self._reply(json.dumps({"name": name}).encode(), code=200)
        except ValueError as ex:
            self._reply(json.dumps({"error": str(ex)}).encode(), code=400)

    def _write_relaunch(self):   # THE SUPERVISOR STARTED AGAIN, by an ask of this computer's (2026-09-29): its tree ends - this server included - and its launcher, or one opened where none stands, starts the next (_relaunch_in)
        try:
            self._reply(json.dumps(_relaunch()).encode(), code=200)
        except Exception as ex:
            self._reply(json.dumps({"error": str(ex)[:300]}).encode(), code=400)

    def _write_account_cmd(self):   # a command for the ACCOUNT LAYER (2026-09-28): flatten a name, repair a book's day - appended to the account's commands.jsonl, acted on at the trader's next round
        from urllib.parse import urlparse, parse_qs
        q = parse_qs(urlparse(self.path).query)
        try:
            self._reply(json.dumps(_account_cmd({k: v[0] for k, v in q.items()})).encode(), code=200)
        except ValueError as ex:
            self._reply(json.dumps({"error": str(ex)}).encode(), code=400)

    def _write_books_new(self):   # A BOOK FROM THE PANE (2026-10-25): books/<slug>.json written for a saved mix; the trader trades it from its next round
        from urllib.parse import urlparse, parse_qs
        q = parse_qs(urlparse(self.path).query)
        try:
            self._reply(json.dumps(_books_new({k: v[0] for k, v in q.items()})).encode(), code=200)
        except ValueError as ex:
            self._reply(json.dumps({"error": str(ex)}).encode(), code=400)

    def _write_books_cmd(self):   # a command for the trader: appended to the book's commands.jsonl, acted on at its next cycle (pause / resume / remove)
        from urllib.parse import urlparse, parse_qs
        q = parse_qs(urlparse(self.path).query)
        name = (q.get("name") or [""])[0].strip(); cmd = (q.get("cmd") or [""])[0].strip()
        try:
            self._reply(json.dumps(_books_cmd(name, cmd)).encode(), code=200)
        except ValueError as ex:
            self._reply(json.dumps({"error": str(ex)}).encode(), code=400)

    def _write_saved(self):   # YOUR SAVED STRATEGIES (2026-10-15): /saved?do=save&name=<name> with the recipe as the body, /saved?do=delete&name=<name> -> what /saved serves (library/saved_strategies.py: one reader and one writer)
        from urllib.parse import urlparse, parse_qs
        import saved_strategies as _ss
        q = parse_qs(urlparse(self.path).query)
        do, name = (q.get("do") or [""])[0], (q.get("name") or [""])[0]
        try:
            if do == "save":
                _ss.save(name, json.loads(self._body.decode("utf-8") or "null"), machine=_machine(self.headers))   # WHO MADE A SAVED STRATEGY: whose ask this is, read here alone - never a field of the recipe
            elif do == "delete":
                _ss.delete(name, machine=_machine(self.headers))
            else:
                raise ValueError("/saved?do=save or do=delete, with a name")
            self._reply(json.dumps(_saved_list()).encode(), code=200)   # the store as it holds it (A SAVED STRATEGY IS SERVED AS THE STORE HOLDS IT)
        except ValueError as ex:
            self._reply(json.dumps({"error": str(ex)}).encode(), code=400)

    def _write_lines(self):   # THE SAVED LINES (2026-11-04, ONE LANGUAGE): /lines?do=save&key=<key> with the definition as the body ({spec, words, holes}), /lines?do=delete&key=<key> -> {"lines": what /machines serves} (library/lines.py: the one store, the server validates)
        from urllib.parse import urlparse, parse_qs
        import lines as _lines
        q = parse_qs(urlparse(self.path).query)
        do, key = (q.get("do") or [""])[0], (q.get("key") or [""])[0]
        try:
            if do == "save":
                _lines.save(key, json.loads(self._body.decode("utf-8") or "null"))
            elif do == "delete":
                _lines.delete(key)
            else:
                raise ValueError("/lines?do=save or do=delete, with a key")
            self._reply(json.dumps({"lines": _lines.served(), "removed": _lines.removed()}).encode(), code=200)
        except ValueError as ex:
            self._reply(json.dumps({"error": str(ex)}).encode(), code=400)

    def _write_mixes(self):   # YOUR SAVED MIXES (2026-10-24): /mixes?do=save&name=<name> with the mix as the body, /mixes?do=delete&name=<name> -> {"mixes": {name: mix}} (library/mix.py: one reader, one writer)
        from urllib.parse import urlparse, parse_qs
        import mix as _mix
        q = parse_qs(urlparse(self.path).query)
        do, name = (q.get("do") or [""])[0], (q.get("name") or [""])[0]
        try:
            if do == "save":
                got = _mix.save(name, json.loads(self._body.decode("utf-8") or "null"))
            elif do == "delete":
                got = _mix.delete(name)
            elif do == "rename":                                                        # the mix moves to its new name, the edited content with it (2026-10-25)
                got = _mix.rename((q.get("from") or [""])[0], name, json.loads(self._body.decode("utf-8") or "null"))
            else:
                raise ValueError("/mixes?do=save, do=rename (with from=<the old name>) or do=delete, with a name")
            self._reply(json.dumps({"mixes": got}).encode(), code=200)
        except ValueError as ex:
            self._reply(json.dumps({"error": str(ex)}).encode(), code=400)

    def _write_watchlist(self):
        # Persist a ticker to the watchlist: /watchlist -> library/data/watchlist.txt (every watched name;
        # the monitor list, a second one, was removed 2026-09-13 - it duplicated the watchlist).
        # Store rules: deduped, one per line, git-synced, server-authoritative; writes
        # are ATOMIC (temp+replace) so a crash can't truncate the list — a failure is loud, never silent.
        from urllib.parse import urlparse, parse_qs
        q = parse_qs(urlparse(self.path).query)
        tk = (q.get("add") or [""])[0]
        rm = (q.get("remove") or [""])[0]
        import watchlist as _wl                                     # THE WATCHLIST'S ONE READER AND WRITER (library/watchlist.py, 2026-10-03)
        import dataset_query
        try:                                                        # A LINE IS MATCHED BY ITS SECURITY: a security a line names already is not written twice, a remove takes every line naming it; the reply names each security under its record's id (dataset_query.watched)
            if rm:
                _wl.remove(rm, same=dataset_query.own_name)
                body = json.dumps({"ok": True, "removed": _wl.norm(rm), "names": dataset_query.watched()}).encode()
            else:
                _wl.add(tk, same=dataset_query.own_name)
                body = json.dumps({"ok": True, "added": _wl.norm(tk), "names": dataset_query.watched()}).encode()
            self._reply(body, code=200)
        except ValueError as ex:
            self._reply(json.dumps({"error": str(ex)}).encode(), code=400)   # the writer's own words (watchlist.py: "@@@ is not a name: ..."), shown at the star that asked

    def _write_bye(self):
        # pagehide beacon: the (last) tab is closing -> arm a short exit fuse.
        # A reload or a surviving tab cancels it with its next request/heartbeat.
        with _hb_lock:
            _hb["bye"] = time.time() + 25
        self.send_response(204)
        self.end_headers()

    def _write_cancel(self):   # a newer client state superseded a running compute: kill it mid-loop (derivations._prog raises JobCancelled at its next tick). Fire-and-forget from the client; idempotent; a job that already finished is a no-op
        from urllib.parse import urlparse, parse_qs
        import derivations
        q = parse_qs(urlparse(self.path).query)
        arrived = time.time()                # the moment the cancel arrived: a reply that finished is judged against it (the server's own clock, never the page's)
        derivations.cancel_job((q.get("job") or [""])[0] or None)
        _cp = _POOL.port_of((q.get("job") or [""])[0]) if _POOL is not None else None
        if _cp is not None:                  # the job runs in exactly ONE process, and the pool knows which: the cancel goes there alone, a write as it came
            try:
                _hop(_cp, self.path, self.asker, body=b"", timeout=2).read()
            except Exception:
                pass                         # fire-and-forget end to end: the client never waits on this
        self._reply(json.dumps({"ok": True, "at": arrived}).encode(), code=200)

    def _get(self):
        """THE TASK SYSTEM (2026-10-13: every input cancels the work it made pointless at once): every request is bound to the job
        the page named (job=) for its whole life in this one place - every loop that costs time checks it (derivations.tick / check) -
        and a cancelled one answers {"aborted": job}, which the page discards. A proxied request carries its job to the child, whose
        own _get binds it there."""
        import derivations as _dv
        from urllib.parse import urlparse as _up, parse_qs as _pq
        job = None if _family(self.path, "/progress") else (_pq(_up(self.path).query).get("job") or [None])[0]   # /progress NAMES other asks' jobs: they are not its own (an ask's end clears its job's cancel); a cancel is a write (WRITES), never a GET
        _dv.bind(job)
        _dv.waits_into(self._ask_waits)
        try:
            _dv.check()                                # a job already cancelled is never started (a cancel that overtook its ask)
            self._get1()
        except _dv.JobCancelled as c:
            self._ask_cancelled, self._ask_stopped = True, c.after_ms()
            if not self._replied:
                self._reply(json.dumps({"aborted": job, "after_ms": self._ask_stopped}).encode(), code=200)   # after_ms: the server's own stamp - from the cancel's arrival to this reply (the contract's number)
        finally:
            _dv.waits_into(None)
            self._ask_cancelled_at = _dv.cancelled_at(job)   # read before its end clears it: where the user's wait for this ask ended (_ask_said)
            _dv._progdone(job)                         # the ask's job ends with it (the worker gives every forwarded ask one)
            _dv.bind(None)

    def _get1(self):
        """A READ IS REACHED BY ITS NAME: the path before the query, in READS, and by nothing else - a path that is no route of it is a file
        beside this one, or 404."""
        read = READS.get(self.path.split("?", 1)[0])
        if read is None:
            super().do_GET()
            return
        # THE PROCESS SPLIT: heavy whole-universe computations go to the compute child (its own
        # interpreter, its own GIL) so a chart/candle request never waits out a treemap build.
        # /progress answers locally for
        # this process's own jobs (cold minute fetches) and falls through to the child otherwise;
        # a cancel (a POST, Handler._write_cancel) stops the job here and at the one child the pool names.
        for _name, _takes in CHILDREN:                   # THE COMPUTE FAMILIES (one table): a process of the family's pool answers it
            if _POOL is not None and _takes(self.path):
                self._proxy(_name)
                return
        read.make(self)

    def _read_asks(self):   # WHAT EACH PROCESS IS SERVING NOW AND HOW ITS LAST ASKS ENDED (2026-11-04): this one's, and each child's
        now = time.time()
        out = {os.environ.get("ORCHARD_FAMILY") or "worker": {"asks": [dict(a, age=round(now - a["at"], 3)) for a in list(_ASKS.values())], "done": list(_ASKS_DONE)}}
        for _cn, _cp in (_POOL.ports() if _POOL is not None else []):   # A FAMILY'S ASKS ARE ITS MEMBERS' (the pool): each member's under its family, each ask naming the member's port
            fam_ = out.setdefault(_cn, {"asks": [], "done": []})
            try:
                got_ = json.loads(_hop(_cp, "/asks", self.asker, machine=True, timeout=5).read()).get(_cn) or {}
                fam_["asks"] += [dict(a, port=_cp) for a in got_.get("asks", [])]
                fam_["done"] += [dict(a, port=_cp) for a in got_.get("done", [])]
            except Exception as e:
                fam_.setdefault("errors", {})[str(_cp)] = _said_of(e)
        self._reply(json.dumps(out).encode(), code=200)

    def _read_wants(self):   # THE CUBES AND THE FILES THIS PROGRAM'S READS ASKED FOR (2026-11-04, world.want, candle_store.want_file): this process's and each child's; the refresh asks it of the live server alone
        import candle_store as _cs
        import world as _wd
        cubes, files = dict(_wd.WANTS), set(_cs.WANTED_FILES)
        for _f, _cp in (_POOL.ports() if _POOL is not None else []):
            _got = json.loads(_hop(_cp, "/wants", self.asker, machine=True, timeout=5).read())   # the worker's own ask of its member, never one of the user's
            cubes.update(_got["cubes"])
            files.update(tuple(x) for x in _got["files"])
        self._reply(json.dumps({"cubes": cubes, "files": sorted(files)}).encode(), code=200)

    def _read_ring_video(self):   # THE VIDEO RING, read back (2026-10-28): /ring/video -> {machines}; /ring/video?machine=<name>[&from=<ms>&to=<ms>] -> {segments}; /ring/video?machine=<name>&segment=<name> -> the MP4 itself
        from urllib.parse import urlparse, parse_qs
        import ring as _ring
        q = {k: v[0] for k, v in parse_qs(urlparse(self.path).query).items()}
        try:
            if q.get("segment"):
                segs = {s["name"]: s for s in _ring.video_segments(q.get("machine", ""))}
                if q["segment"] not in segs:
                    raise ValueError("no segment %s of machine %s" % (q["segment"], q.get("machine")))
                body = (_ring.video_root() / q["machine"] / q["segment"]).read_bytes()
                self.send_response(200); self.send_header("Content-Type", "video/mp4"); self.send_header("Content-Length", str(len(body))); self.end_headers(); self.wfile.write(body)
                return
            if q.get("machine"):
                d = {"machine": _ring.machines().get(q["machine"]), "segments": _ring.video_segments(q["machine"], t0=int(q["from"]) if q.get("from") else None, t1=int(q["to"]) if q.get("to") else None)}
            else:
                d = {"machines": _ring.machines()}
            self._reply(json.dumps(d).encode(), code=200)
        except ValueError as ex:
            self._reply(json.dumps({"error": str(ex)}).encode(), code=400)

    def _read_ring(self):   # THE RING, read back (2026-10-27): /ring -> {browsers}; /ring?browser=<id>[&from=<ms>&to=<ms>] -> {browser, frames}; /ring?browser=<id>&frame=<name> -> the frame itself (library/ring.py; app/ring.html lays one out)
        from urllib.parse import urlparse, parse_qs
        import ring as _ring
        q = {k: v[0] for k, v in parse_qs(urlparse(self.path).query).items()}
        try:
            if q.get("frame"):
                d = _ring.read(q.get("browser", ""), q["frame"])
            elif q.get("browser"):
                d = {"browser": _ring.browsers().get(q["browser"]), "frames": _ring.frames(q["browser"], t0=int(q["from"]) if q.get("from") else None, t1=int(q["to"]) if q.get("to") else None)}
            else:
                d = {"browsers": _ring.browsers()}
            self._reply(json.dumps(d).encode(), code=200)
        except ValueError as ex:
            self._reply(json.dumps({"error": str(ex)}).encode(), code=400)

    def _read_proving(self):   # WHAT A PROVING INSTANCE STANDS ON (2026-10-31): its moment and the code it runs (proving.code_stamp at its start) - a research bench is taken up again only while both are the checkout's and the world's as they are now
        if not XT.frozen():
            self._reply(json.dumps({"error": "not a proving instance"}).encode(), code=404)
            return
        self._reply(json.dumps({"now": XT.now_ns() // 1_000_000, "code": _CODE_STAMP}).encode(), code=200)

    def _read_edge(self):   # THE LIVE EDGE (2026-10-15: a cursor at its right end stands at the latest moment the market was trading in the parts shown - exchange_time.latest_traded, the chart's own live edge, never the clock itself): {"t": epoch ms, "again": ms before the feed may hold a newer candle, "now": THE INSTANCE'S NOW (epoch ms, exchange_time.now: the wall clock, or the moment ORCHARD_NOW pins), "frozen": whether that now stands still} - the page's one source of what moment it is
        from urllib.parse import urlparse, parse_qs
        import exchange_time as _XT
        import candles as _candles
        import candles_archive as _arc
        q = parse_qs(urlparse(self.path).query)
        parts, _pool = _candles.parts_of_eth((q.get("eth") or ["0"])[0])
        now = _XT.now_ns()
        t = _XT.latest_traded(_XT.Calendar.xnys(), now, parts)
        self._reply(json.dumps({"t": t // 1_000_000, "again": _arc.FEED_LEN // 1_000_000, "now": now // 1_000_000, "frozen": _XT.frozen()}).encode(), code=200)

    def _read_slots(self):   # THE SLOTS OF A SIZE OVER A STRETCH (the world program's step 4, 2026-10-13): every candle the one cut lays over [a, b) - a pane's slider walks them, its cursor one of them; binary: n starts then n ends, float64 epoch ms (exchange_time.slots is the bottom layer; the page lays nothing)
        from urllib.parse import urlparse, parse_qs
        import exchange_time as _XT
        import candles as _candles
        import numpy as _np
        q = parse_qs(urlparse(self.path).query)
        g1 = lambda k, d=None: (q.get(k) or [d])[0]
        try:
            res = g1("res")
            if not res or g1("a") in (None, "") or g1("b") in (None, ""):
                raise ValueError("the slots of a size over a stretch: res=<size>&a=<epoch ms>&b=<epoch ms>")
            parts, pool = _candles.parts_of_eth(g1("eth") or "0")
            sl = _XT.slots(_XT.Calendar.xnys(), int(g1("a")) * 1_000_000, int(g1("b")) * 1_000_000, res, parts, pool)
            arr = _np.array([[s_ for s_, _e in sl], [e_ for _s, e_ in sl]], dtype=_np.int64).reshape(2, -1) // 1_000_000
            body = arr.astype(_np.float64).tobytes()
        except (ValueError, KeyError) as e:
            self._reply(json.dumps({"error": str(e)}).encode(), code=400)
            return
        except Exception as e:
            self._error(e)
            return
        self.send_response(200)
        self.send_header("Content-Type", "application/octet-stream")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _read_cadences(self):   # THE CADENCES A CLUSTERING REFUSES: /cadences?res=<its candles' size>&sizes=1D,1W,1M -> {refused: {size: why in words, or null}} (exchange_time.cadence_refused)
        from urllib.parse import urlparse, parse_qs
        import exchange_time as _XT
        q = parse_qs(urlparse(self.path).query)
        res_ = (q.get("res") or [""])[0]
        szs = [sz for sz in (q.get("sizes") or [""])[0].split(",") if sz]
        try:
            cal = _XT.Calendar.xnys()
            self._reply(json.dumps({"res": res_, "refused": {sz: _XT.cadence_refused(cal, res_, sz) for sz in szs}}).encode(), code=200)
        except ValueError as e:
            self._reply(json.dumps({"error": str(e)}).encode(), code=400)

    def _read_words(self):   # each size as a person says it (exchange_time.words): /words?sizes=1D,15m,126D
        from urllib.parse import urlparse, parse_qs
        import exchange_time as _XT
        q = parse_qs(urlparse(self.path).query)
        szs = [sz for sz in (q.get("sizes") or [""])[0].split(",") if sz]
        try:
            self._reply(json.dumps({"words": {sz: _XT.words(sz) for sz in szs}}).encode(), code=200)
        except ValueError as e:
            self._reply(json.dumps({"error": str(e)}).encode(), code=400)

    def _read_calendar(self):   # THE EXCHANGE'S SESSIONS (2026-10-09; since step 4 the page asks /slots and /words instead - a rig may still read the calendar's own facts here): each session's regular open and close and its trading day's start and end (ms) from `from` through today, and how many candles of each size in `sizes` a session holds - the page measures a window's place and length in trading time with them and computes none itself (exchange_time is the bottom layer)
        from urllib.parse import urlparse, parse_qs
        import exchange_time as _XT
        q = parse_qs(urlparse(self.path).query)
        cal = _XT.Calendar.xnys()
        frm, today = (q.get("from") or [cal.dates[0]])[0], _XT.begun_by(cal, _XT.now_ns())   # through the trading day begun by now (the calendar's today)
        ks = [k for k, d in enumerate(cal.dates) if frm <= d and k <= today]
        pre, op, cl, post = (a // 1_000_000 for a in _XT.day_parts(cal))
        szs = [sz for sz in (q.get("sizes") or [""])[0].split(",") if sz]
        self._reply(json.dumps({"dates": [cal.dates[k] for k in ks], "pre": [int(pre[k]) for k in ks], "post": [int(post[k]) for k in ks],
                                "words": {sz: _XT.words(sz) for sz in szs}}).encode(), code=200)   # each size as a person says it (exchange_time.words)

    # THE WINDOW IS TWO MOMENTS (2026-10-12): the page asks for a window of n slots of a size ending at / starting at / around
    # a moment (end=live: now; first=<ms>: the end of the slot holding the security's first moment), or names its own [a, b), and the server answers with
    # the moments and, given the size menu, THE AUTOMATIC SIZE - the one with the most slots over the window that puts at most `max`
    # there (exchange_time.pick, the real count by the cut). `min`: a window widened to hold at least that many slots of the size.
    # /window?res&eth[&ticker=<the series>]&n|a&b&end=<ms|live>[&whole=1]|first=<ms>|start=<ms>|around=<ms>[&shift=<signed slots>&shift_size][&a&b][&sizes&max][&min]
    # THE WINDOW KEEPS NO COUNT: a window laid at a moment (end, first, start, around) is as wide as a count of its own (n: a period's units) or as the view it
    # moves (a and b: its slots of the size asked, counted here at the moment it is asked - the page keeps no count of its own); a and b alone are the window itself
    def _read_window(self):
        from urllib.parse import urlparse, parse_qs
        import exchange_time as _XT
        import candles as _candles
        q = parse_qs(urlparse(self.path).query)
        g1 = lambda k, d=None: (q.get(k) or [d])[0]
        try:
            cal = _XT.Calendar.xnys()
            res = g1("res", "1D")
            parts, pool = _candles.parts_of_eth(g1("eth", "0"))
            clock = _candles.series_clock(g1("ticker"))               # THE CLOCK OF THE SERIES (candles.series_clock, 2026-10-13): the wall clock for a listing that is active, the end of its life for one that has ended - its newest candle is laid from it (a 6M window of a name taken private in April ended at the market's newest slot and held its last week alone)
            now = _XT.latest_traded(cal, clock, parts)                # THE LATEST MOMENT THE MARKET WAS TRADING by that clock, in the parts shown - never the clock itself (Monday 00:45: Friday's close)
            ms = lambda v: int(v) * 1_000_000
            live = False
            given = lambda k: g1(k) not in (None, "")
            anchored = any(given(k) for k in ("end", "first", "start", "around"))
            if not anchored and given("a") and given("b"):
                a, b = ms(g1("a")), (now if g1("b") == "live" else ms(g1("b")))
                live, b_out = g1("b") == "live", b
                if live:                                                # the page's own live window is laid through the newest slot (its `n` counts that slot, drawn or not yet)
                    nw = _XT.slot_at(cal, now - 1, res, parts, pool)
                    if nw:
                        b = nw[1]
            else:
                if given("n") == (given("a") and given("b")):
                    raise ValueError("a window laid at a moment names its count (n) or the view it moves (a and b): one of them")
                if given("n"):
                    n = int(g1("n"))
                else:                                                   # AS WIDE AS THE VIEW IT MOVES: the view's slots of the size, begun in [a, b) - a live view's through the slot under way
                    n = _XT.count(cal, ms(g1("a")), now if g1("b") == "live" else ms(g1("b")), res, parts, pool)
                    if n < 1:
                        raise ValueError("the view moved holds no slot of %s" % _XT.words(res))
                anchor = {}
                if g1("end") == "live" and not int(g1("shift", "0")):     # THROUGH THE NEWEST CANDLE (exchange_time.newest_window): the slot under way and n slots, or - a period button, whole=1 - the slot under way plus n whole slots before it
                    anchor["end"] = None
                    a, b = _XT.newest_window(cal, clock, n, res, parts, pool, whole=g1("whole", "0") == "1")
                elif g1("end") not in (None, ""):
                    anchor["end"] = now if g1("end") == "live" else ms(g1("end"))   # a stride counts from the latest traded moment itself (from the slot's end it would walk the slot's own future)
                elif g1("first") not in (None, ""):                     # the window ending with the security's first slot (the page knows its first moment)
                    s0 = _XT.slot_at(cal, ms(g1("first")), res, parts, pool)
                    if s0 is None:
                        raise ValueError("no slot holds the first moment asked")
                    anchor["end"] = s0[1]
                elif g1("start") not in (None, ""):
                    anchor["start"] = ms(g1("start"))
                else:
                    anchor["around"] = ms(g1("around"))
                sh = int(g1("shift", "0"))
                if sh and anchor.get("end") is not None:                # A STRIDE MOVES THE END MOMENT by |shift| slots of shift_size, keeping its place inside its slot (exchange_time.stride): a stride back and the same one forward return to it (laid as a window edge it lost the place, and a stride back from a live window took two forward while the market traded)
                    anchor["end"] = _XT.stride(cal, anchor["end"], sh, g1("shift_size", res), parts, pool)
                tk_w = g1("ticker")
                if anchor.get("end") is not None and tk_w and tk_w in _candles.dq._load()["by_t"]:   # THE START IS A WALL (2026-11-10, the suite's 'start is a wall' honest at last: a step back at the wall laid the window 21 days before the first candle, and the step had read before the reply came): a window asked by its end never ends before the security's first slot - it is laid at the wall, the window ending with that slot (as `first` asks it); the left mirror of a live window holding the slots that exist
                    f_w = _candles.first_moment(tk_w, res, parts, pool)   # the security's first candle of the size (the drag's left wall: one fact)
                    s_w = _XT.slot_at(cal, ms(f_w), res, parts, pool) if f_w is not None else None
                    if s_w is not None and anchor["end"] < s_w[1]:
                        anchor["end"] = s_w[1]
                if anchor.get("end", 0) is not None:
                    a, b = _XT.window(cal, res, n, parts, pool, **anchor)
                b_out = anchor["end"] if anchor.get("end") is not None else b   # AN ASK THAT NAMES ITS END KEEPS IT AS THE WINDOW'S END (the slots drawn are those begun in it, the one holding the end as it stands there); one laid from its start or its middle ends with its last slot
                nw = _XT.slot_at(cal, now - 1, res, parts, pool)       # THE NEWEST SLOT of the size: the one holding the latest traded moment
                live = b_out > (nw[0] if nw else now - 1)              # A WINDOW REACHING THE NEWEST SLOT IS LIVE (as a drag to the newest candle makes it): its end lies in that slot or after it - through the newest candle, refreshed as it forms; judged on the window, never on how it was asked
                if live and nw and not (g1("end") == "live" and not sh):   # A LIVE WINDOW IS n SLOTS THROUGH THE NEWEST SLOT (its end the newest slot's own end, so a stride back and forward lands on the same n)
                    a, b = _XT.back(cal, nw[1], n, res, parts, pool), nw[1]
            if live and b > now:                                        # A LIVE WINDOW HOLDS THE SLOTS THAT EXIST (2026-11-03): a period's unit under way reaches past now (6M in November = through Dec 1), so the pick and the count ran over
                b = now                                                 # the calendar's future (293 slots at 4h, 256 of them real) and a jump keeping the count grew the window; the stretch ends at now - the slots begun by now
            counts = None
            szs = [sz for sz in (g1("sizes") or "").split(",") if sz]
            if szs:
                res, counts = _XT.pick(cal, a, b, szs, int(g1("max", "300")), parts, pool)
            if live:                                                    # the end served is the newest slot's end at the size laid (the slot under way, drawn with what is known so far)
                nw2 = _XT.slot_at(cal, now - 1, res, parts, pool)
                if nw2 and nw2[1] > b:
                    b = nw2[1]
            least = int(g1("min", "0"))
            if least and _XT.count(cal, a, b, res, parts, pool) < least:
                a = _XT.back(cal, b, least, res, parts, pool)
            self._reply(json.dumps({"a": a // 1_000_000, "b": "live" if live else b_out // 1_000_000, "end": b // 1_000_000, "now": now // 1_000_000, "res": res, "counts": counts,
                                    "n": _XT.count(cal, a, b, res, parts, pool)}).encode(), code=200)   # end: the window laid, a moment even when live (the slot under way's end); now: the latest traded moment it was laid by; n: the window's slots by the cut (the count the arrows keep - the drawn candles may be fewer while the feed trails the clock)
        except (ValueError, KeyError) as e:
            self._reply(json.dumps({"error": str(e)}).encode(), code=400)
        except Exception as e:
            self._error(e)

    # WHAT A (WINDOW, SIZE) PAIR WOULD NEED (2026-10-13: the impossible and the too heavy greyed, with the reason):
    # /fit?name=<measure>&set&floor&b=<ms>&win=<signed size>|&a&b&sizes=1m,5m,..&eth[&cw=<size>] -> {size: {slots, names, bytes, ok, why}}
    def _read_fit(self):
        from urllib.parse import urlparse, parse_qs
        import derivations
        import comove as _cmv
        import exchange_time as _XT
        import candles as _candles
        import world as _world
        import dataset_query as _dq
        q = parse_qs(urlparse(self.path).query)
        g1 = lambda k, d=None: (q.get(k) or [d])[0]
        try:
            name = g1("name") or "return"
            kind = g1("set") or "sp500"
            floor = float(g1("floor") or "50000000")
            eth = g1("eth") or "0"
            cw = (int(g1("cw")), g1("cwres") or None) if g1("cw") else None    # the crowd window: a count of candles of its own size (cwres; absent: the measure's)
            cal = _XT.Calendar.xnys()
            parts, pool = _candles.parts_of_eth(eth)
            out = {}
            for size in [x for x in (g1("sizes") or _dq.SIZE).split(",") if x]:
                a, b = _stretch(q, size, eth)
                slots = _XT.count(cal, a, b, size, parts, pool)                   # the window's own candles of this size: those begun in it
                n, m, nbytes, view = _world.fit(_dq._load(), kind, floor, size, derivations._reach(name, cal, a, b, size, parts, (cw[0], cw[1] or size) if cw else None, _dq._load()), b, parts)
                why = None
                if slots < 1:
                    why = "no candle of this size lies in the window"
                elif name == "cluster" and slots - 1 < _cmv.CMV_MIN_OVERLAP:   # the clustering's floor (comove.CMV_MIN_OVERLAP returns inside the window): a shorter window clusters nothing - greyed, with the count
                    why = "the clustering needs %d returns inside the window, this size gives %d" % (_cmv.CMV_MIN_OVERLAP, max(0, slots - 1))
                elif nbytes > _world.KEPT_BUDGET:
                    why = "too heavy: %.1f GB of candles over the measure's reach, the kept budget is %.0f GB" % (nbytes / 1e9, _world.KEPT_BUDGET / 1e9)
                out[size] = {"slots": slots, "names": n, "reach": m, "bytes": nbytes, "ok": why is None, "why": why}
            self._reply(json.dumps(out).encode(), code=200)
        except (ValueError, KeyError) as e:
            self._reply(json.dumps({"error": str(e)}).encode(), code=400)
        except Exception as e:
            self._error(e)

    # Data freshness, surfaced so the browser can SHOW it: the status refresh.py DERIVES from real state
    # (store completeness, the dataset's through-date, the worker's phase/progress, the last error) and
    # writes at every transition; served back as-is.
    def _read_datastatus(self):
        try:
            import candles_archive as _arc
            import brokers
            here = dict(brokers=brokers.offered(), alerts=_alerts()) if self.asker == asker.OWN else {}   # what the broker needs and the owner's alerts (a book halted) are this computer's, as the books are
            body = json.dumps(dict(refresh.reach() if _VERIFY else refresh.served(), **here, events_at=_events_at(), feed_behind=XT.words(_arc.FEED_BEHIND), feed_delay_ms=_arc.FEED_DELAY // 1_000_000, settle_ms=_arc.SETTLED_AFTER // 1_000_000)).encode()   # what each broker thing needs, given or the reason (brokers.offered: the page greys what is not given, learning a change with this poll), the alert bar, the moment the events feed last learned something (_events_at: the page reads /events again when it moved), how far the feed trails the market (the one fact: in words for the reader, in milliseconds for the page's clock) and how long past a part's end its candles keep arriving ride the status poll; the refresh's process derives and writes the status with its work; a verify instance does no data work, so it serves where its data reaches (refresh.reach), derived here
        except Exception as e:
            body = json.dumps({"state": "unknown", **_said.refused({"where": "status", "msg": _said_of(e)})}).encode()
        self._reply(body, code=200)

    # MEMBERSHIP + METADATA — what the browser holds instead of a price matrix (every price fact it
    # shows is served: /candles, /derive, /backtest, ...). /members?set=sp500|expanded[&floor=] -> the
    # kept data's life + every record in the universe on at least one trading day (identity facts: t, name, sector +
    # sector_src, gics, sic, type, kind, shares, eps, earn, first, last - the record's life as moments; no market cap:
    # computed by /derive); &at=<epoch ms> -> the ids whose membership holds as of that moment (the trading day begun before it)
    # on that day (the umask at i); ?names=A,B,C -> the metadata of specific names (benchmarks, the
    # watchlist, any-name search; a name the dataset lacks is absent). Cached per dataset version.
    # ?find=<typed text> -> the security the text names (dataset_query.resolve: an id, the holder of the ticker exactly, else of its
    # upper case, else its last carrier; none = absent). ?held=SPY,QQQ -> {ticker: the id of the security holding it today}.
    def _read_members(self):
        from urllib.parse import urlparse, parse_qs
        import dataset_query
        q = parse_qs(urlparse(self.path).query)
        names = [t for t in (q.get("names") or [""])[0].split(",") if t.strip()]
        find = (q.get("find") or [""])[0]
        held = [t for t in (q.get("held") or [""])[0].split(",") if t]
        shown = [t for t in (q.get("tickers") or [""])[0].split(",") if t]
        try:
            if shown:                                           # ?tickers=<ids> -> the ticker each is shown by (dataset_query.tickers_of): a saved list keeps ids, a person reads tickers
                body = json.dumps({"tickers": dataset_query.tickers_of(shown)}).encode("utf-8")
            elif held:                                            # ?held=SPY,QQQ,XLK -> the permanent ids of the securities holding the tickers the PAGE names (its benchmarks, its sector panes): an edge, asked once at boot
                body = json.dumps({"held": {t: dataset_query.holder_of(t) for t in held}}).encode("utf-8")
            elif find:
                tk = dataset_query.resolve(find)
                if tk:
                    body = dataset_query.members_named([tk])
                else:                                    # a name the world does not have: in words
                    body = json.dumps({"members": [], "said": str(dataset_query.NoSuchSecurity(find))}).encode("utf-8")
            elif names:
                body = dataset_query.members_named(names)
            else:
                kind = (q.get("set") or ["sp500"])[0]
                floor = float((q.get("floor") or ["50000000"])[0])
                at = (q.get("at") or [None])[0]
                body = dataset_query.members(kind, floor, None if at in (None, "") else int(at) * 1_000_000)
        except ValueError as e:
            self._reply(json.dumps({"error": str(e)}).encode(), code=400)
            return
        except FileNotFoundError as e:
            self._no_dataset(e)
            return
        except Exception as e:
            self._error(e)
            return
        self._reply(body, code=200)

    # THE candle service: OHLCV+vw at ANY resolution, from the ONE binary source (dataset.bin daily,
    # unmasked full history; the minute store intraday) via one bucketer. The browser asks for a res and
    # renders what it gets, aggregating nothing — this collapses the four client render forks.
    # /candles?ticker=<id>&res=<size>&t0=<epoch ms>&t1=<epoch ms>&eth=0|1|collapse
    # (the per-candle off-exchange split is an INDICATOR now — /indicators&ind=offex:20b — not a candle flag)
    def _read_candles(self):
        from urllib.parse import urlparse, parse_qs
        import candles as _candles, derivations
        q = parse_qs(urlparse(self.path).query)
        tk = (q.get("ticker") or [""])[0]
        res = (q.get("res") or ["1D"])[0]
        t0, t1 = XT.window_asked(q)
        eth = (q.get("eth") or ["0"])[0]
        job = (q.get("job") or [None])[0]             # progress for a cold minute fetch (intraday months) -> /progress fills a real bar
        prog = (lambda d, t: derivations._prog(job, d, t)) if job else None
        group = (q.get("group") or [None])[0]         # a GROUP average (treemap sector / co-move cluster header): group=<label>&tickers=A,B,C&set=sp500|expanded — the server computes the equal-weight index (candles.group_candles), the browser draws it like any other candles
        own = (q.get("own") or [None])[0]             # an OWN-MOVES lens (viz/comove.py): own=rspy|rall|rclu|rpair -> the residual price path as closes-only candles (daily family only; the ONE candle path, candles.candles(own=)), + the lens's metadata under "own"
        def newest(rows):                              # THE REPLY HOLDS THE NEWEST CANDLE (2026-10-12): the stretch asked reaches the latest traded moment, so its last candle is the newest the data has - a drag reaching it makes the window live
            if not rows:
                return False
            import exchange_time as _XT
            cal = _XT.Calendar.xnys()
            parts, pool = _candles.parts_of_eth(eth)
            return t1 is None or t1 >= _XT.latest_traded(cal, _candles.series_clock(tk), parts)   # THE ASK REACHED THE LATEST TRADED MOMENT BY THE SERIES' CLOCK (candles.series_clock: the wall clock, or the end of an ended security's life): whatever candle it holds last is the newest there is (the feed trails the clock; at a size shorter than its lag the newest candle ends before now, so the candle's own end cannot say)
        try:
            with _candles.unread_noted(in_part=own is None and group is None) as unread:   # A NAME'S OWN CANDLES ARE KEPT NOWHERE: a device is served those held, the rest said; a lens's and a group's are kept, so they stop where some are not held (asking). THE SESSION UNDER WAY NOT READ, NOTED BY THE READ (candles.unread_noted): said in the reply beside the candles
                if own is not None:
                    import comove as _cmv
                    if not tk:
                        raise RuntimeError("no ticker")
                    rows = _candles.candles(tk, res, t0, t1, eth, own=own, progress=prog)
                    self._reply(json.dumps({"ticker": tk, "res": res, "n": len(rows), "candles": rows, "newest": newest(rows), "v": _data_version(), "settled": _world_holds(res), "first": _candles.first_moment(tk, res, *_candles.parts_of_eth(eth)), "own": _cmv.own_meta(tk, own, res), "unread": unread.said()}).encode(), code=200)
                    return
                if group is not None:
                    import group_line as _gl
                    g = _group_of(q)
                    rows = _gl.candles(g["recipe"], g["avg"], res, t0, t1, eth)   # the group's line from the world matrix, one rule at every size (its past, 100 at the open of the candle it is bought at)
                    self._reply(json.dumps({"ticker": group, "res": res, "n": len(rows), "candles": rows, "newest": newest(rows), "v": _data_version(), "settled": _world_holds(res), "first": _gl.first_moment(g["recipe"], g["avg"], res, _candles.parts_of_eth(eth)[0], rows=rows, t0=t0), **_gl.header(g["recipe"], _candles.parts_of_eth(eth)[0]), "born": g["born"] // 1_000_000, "bought": g["bought"] // 1_000_000, "chosen": g["chosen"] // 1_000_000, "recipe": (q.get("recipe") or [""])[0], "avg": g["avg"], "others": _gl.others_word(g["recipe"], _candles.parts_of_eth(eth)[0]), "unread": unread.said()}).encode(), code=200)   # avg: how the line holds its members (THE TITLE SAYS HOW THE LINE HOLDS ITS NAMES, 2026-11-03); members, since, unshown: the header's - the members in force at the moment chosen, read from the members both panes draw by (group_line.header)
                    return
                if not tk:
                    raise RuntimeError("no ticker")
                rows = _candles.candles(tk, res, t0, t1, eth, progress=prog)
                lacks = unread.said()                             # of the candles this chart draws, before the series' first is looked for
                opens = None
                if (q.get("opens") or [""])[0] == "1":                # THE MOMENT EACH CANDLE'S OPEN WAS SET (2026-11-07): the matcher's own (matcher.open_moments), for a reader that holds a fill against it
                    import matcher as _mt, timeline as _tl, exchange_time as _xt
                    opens = [None if m_ is None else m_ // 1_000_000 for m_ in _mt.open_moments(tk, [(r_["t"] * 1_000_000, r_["tEnd"] * 1_000_000) for r_ in rows], _tl.Truncated(_tl.StoreSource(), _xt.Calendar.xnys(), _xt.now_ns()), _xt.Calendar.xnys())]   # the records as known now, as the engine reads them
                self._reply(json.dumps({"ticker": tk, "res": res, "n": len(rows), "candles": rows, "opens": opens, "newest": newest(rows), "v": _data_version(), "settled": _world_holds(res), "first": _candles.first_moment(tk, res, *_candles.parts_of_eth(eth)), "unread": lacks}).encode(), code=200)
        except ValueError as e:                        # a request that cannot mean anything (an intraday own-moves lens, an unknown lens, a name not in the dataset) — the caller's error, said plainly
            self._reply(json.dumps({"error": str(e)}).encode(), code=400)
        except Exception as e:
            self._error(e)
        finally:
            derivations._progdone(job)

    # THE TRADE STRIP (2026-10-03): the page names each source's trades on screen (row key: a, b, pct; ...) and
    # whether a run of one sign merges; the streaks and the row's total come back (trades.strip).
    # /strip?merge=1&rows=chip3:0,4,2.5;6,9,-1.25|strategy:
    def _read_strip(self):
        from urllib.parse import urlparse, parse_qs
        import trades as _trd
        q = parse_qs(urlparse(self.path).query)
        try:
            merge = (q.get("merge") or ["1"])[0] == "1"
            out = {}
            for row in [r for r in (q.get("rows") or [""])[0].split("|") if r]:
                key, _, body = row.partition(":")
                bands = []
                for band in [b for b in body.split(";") if b]:
                    got = band.split(",")
                    bands.append((int(got[0]), int(got[1])) + tuple(float(x) for x in got[2:]))
                out[key] = _trd.strip(bands, merge)
            self._reply(json.dumps({"rows": out}).encode(), code=200)
        except ValueError as e:
            self._reply(json.dumps({"error": "a strip row is key:a,b,pct;... - %s" % e}).encode(), code=400)

    # INDICATORS (L2): server-computed values per candle, for the SAME (ticker|group, res, window) as
    # /candles — arrays aligned to the candle index. ind=ema:20b,ema:200d,rsi:14b,atr:14d,macd:12,26,9b
    # (unit b = candles at this res, d = sessions; see viz/indicators.py for the contract).
    def _read_gains(self):   # THE WINDOW'S GAINS, ONE REPLY ADDRESSED BY THE WINDOW (2026-10-29, the sector stack re-sorting row by row as twelve replies landed): series=<address>;<address>... - each series exactly as /candles addresses it (ticker or group recipe, res, eth, own), without a stretch - and the window t0= / t1= in moments; each series' gain over the window's candles (the first candle's open -> the last close), SPY's over the same candles, the excess, and the order of the series by excess (highest first, none last)
        from urllib.parse import urlparse, parse_qs
        import indicators as _ind
        q = parse_qs(urlparse(self.path).query)
        t0, t1 = XT.window_asked(q)
        try:
            items = []
            for piece in [p for p in (q.get("series") or [""])[0].split(";") if p]:
                sq = parse_qs(piece)
                g = lambda k: (sq.get(k) or [None])[0]
                items.append((g("ticker"), _group_of(sq) if g("recipe") else None, g("res") or "1D", g("eth") or "0", g("own")))
            if not items:
                raise RuntimeError("no series (series=)")
            rows = _ind.window_gains_of(items, t0, t1)
            self._reply(json.dumps({"rows": rows, "order": _ind.ranked(rows)}).encode(), code=200)
        except Exception as e:
            self._error(e)

    def _read_indicators(self):
        from urllib.parse import urlparse, parse_qs
        import indicators as _ind
        import re as _re
        import derivations
        q = parse_qs(urlparse(self.path).query)
        specs = [s for s in _re.split(r",(?=[a-z$(])", (q.get("ind") or [""])[0]) if s.strip()]   # a new spec starts at a comma before a letter: a name begins with one, a parameter list (macd:12,26,9) never does - and a spec may have no parameters at all (wiggle, rvwap)
        tk = (q.get("ticker") or [""])[0]
        res = (q.get("res") or ["1D"])[0]
        t0, t1 = XT.window_asked(q)
        eth = (q.get("eth") or ["0"])[0]
        group = (q.get("group") or [None])[0]
        i0 = (q.get("i0") or [None])[0]               # the client's VISIBLE bar range, for window-relative specs (range VWAP): the server computes over exactly those bars
        i1 = (q.get("i1") or [None])[0]
        own = (q.get("own") or [None])[0]             # the series' own-moves lens (same address as /candles?own=): the indicators run over the OWN closes
        job = (q.get("job") or [None])[0]             # progress for a cold minute fetch (CMF fine over daily-family candles) -> /progress fills a real bar
        prog = (lambda d, t: derivations._prog(job, d, t)) if job else None
        try:
            if not specs:
                raise RuntimeError("no indicator specs (ind=)")
            if group is not None:
                out = _ind.indicators(specs, group=_group_of(q), res=res, t0=t0, t1=t1, i0=i0, i1=i1, progress=prog)
                self._reply(json.dumps({"ticker": group, "res": res, **out}).encode(), code=200)
                return
            if not tk:
                raise RuntimeError("no ticker")
            out = _ind.indicators(specs, ticker=tk, res=res, t0=t0, t1=t1, eth=eth, i0=i0, i1=i1, progress=prog, own=own)
            self._reply(json.dumps({"ticker": tk, "res": res, **out}).encode(), code=200)
        except ValueError as e:                        # a request that cannot mean anything (an intraday own-moves lens) — said plainly
            self._reply(json.dumps({"error": str(e)}).encode(), code=400)
        except Exception as e:
            self._error(e)
        finally:
            derivations._progdone(job)

    # PROFILES (L2): the volume-at-price / impact / $-at-VWAP profile of the VISIBLE candles i0..i1, out of
    # the finest candles stored under them, and the positioning-ledger family (the whole history through the
    # last visible candle, binned at the client's dollar step). Same series address as /candles.
    # /profile?<series>&src=vol|walls|vwapd|flow|flownet|flownetfar|flowboth&i0&i1&nbins&dollar&inv&dstep
    def _read_profile(self):
        from urllib.parse import urlparse, parse_qs
        import profiles as _prof
        import derivations
        q = parse_qs(urlparse(self.path).query)
        g1 = lambda k, d=None: (q.get(k) or [d])[0]
        tk = g1("ticker", "")
        res, eth, group = g1("res", "1D"), g1("eth", "0"), g1("group")
        t0, t1 = XT.window_asked(q)
        src = g1("src", "vol")
        i0, i1 = g1("i0"), g1("i1")
        nbins = int(g1("nbins", "64")); dollar = g1("dollar", "0") == "1"; inv = g1("inv", "0") == "1"
        dstep = float(g1("dstep")) if g1("dstep") not in (None, "") else None
        own = g1("own")                               # the series' own-moves lens (same address as /candles?own=): refused — volume-at-price is a raw-price fact and cannot sit on a residual axis
        job = g1("job")                               # progress for the trading days the store lacks, asked cold
        prog = (lambda d, t: derivations._prog(job, d, t)) if job else None
        try:
            if group is not None:
                out = _prof.profile(src, group=_group_of(q), res=res, t0=t0, t1=t1, i0=i0, i1=i1, nbins=nbins, dollar=dollar, inv=inv, dstep=dstep)
                self._reply(json.dumps({"ticker": group, "res": res, **out}).encode(), code=200)
                return
            if not tk:
                raise RuntimeError("no ticker")
            out = _prof.profile(src, ticker=tk, res=res, t0=t0, t1=t1, eth=eth, i0=i0, i1=i1, nbins=nbins, dollar=dollar, inv=inv, dstep=dstep, progress=prog, own=own)
            self._reply(json.dumps({"ticker": tk, "res": res, **out}).encode(), code=200)
        except ValueError as e:                        # a request that cannot mean anything (a profile over an own-moves series) — said plainly
            self._reply(json.dumps({"error": str(e)}).encode(), code=400)
        except Exception as e:
            self._error(e)
        finally:
            derivations._progdone(job)

    # The SETUP SCREEN (the List panel's "setup" metric): the breakout detector's live state at day i over the
    # universe or an explicit names list — viz/tape.setup_screen over the same matrix the engine trades.
    # /setups?i=<dayIdx>&w=<window>[&names=A,B,C]
    def _read_setups(self):   # THE SETUP SCREEN ON THE MATRIX (step 4c): /setups?b=<ms>&win=<signed size>&res=<size>[&names=] - the List's window at its size, the detector's spans in candles of that size before it
        from urllib.parse import urlparse, parse_qs
        import tape as _tape
        q = parse_qs(urlparse(self.path).query)
        try:
            import dataset_query as _dq
            import exchange_time as _XT
            import candles as _candles
            import world as _world
            res = (q.get("res") or [""])[0]
            if not res:
                raise ValueError("the setup screen runs at a candle size: res=<size>")
            a_, b_ = _stretch(q, res, "0")
            cal = _XT.Calendar.xnys()
            parts, _pool = _candles.parts_of_eth("0")
            a0 = min(a_, _XT.back(cal, b_, max(sp for sp, _l in _tape.SPANS), res, parts))   # the detector reads its longest span of candles before the window's end
            names = [t for t in (q.get("names") or [""])[0].split(",") if t] or None
            key = ("setups", _dq._load()["mtime"], res, a_, b_, tuple(names or []))

            def make():
                M = _world.matrix(_dq._load(), "full" if names else "sp500", _dq.FLOOR, res, a0, b_, parts, ids=names)
                j0, j1 = M.slots(a_, b_)
                rows = _tape.setup_screen(M, j0, j1 - 1, names) if j1 > j0 else []
                return {"rows": rows, **_laid(res, a_, b_, "0")}
            out = _SETUPS.reply(key, make)
            self._reply(out, code=200)
        except ValueError as e:
            self._reply(json.dumps({"error": str(e)}).encode(), code=400)
        except Exception as e:
            self._error(e)

    # The wall-case DIE: a random S&P name's wall-signal firings (v1 and/or v2) over its whole history in the kept matrix - the deck
    # is the server's (tape.wall_cases over the name's row); the browser only jumps to the dealt candle. /wallcase?v1=1&v2=1&not=<lastKey>
    def _read_wallcase(self):
        from urllib.parse import urlparse, parse_qs
        import tape as _tape, random as _rnd
        q = parse_qs(urlparse(self.path).query)
        try:
            import dataset_query as _dq
            import world as _world
            import candles as _candles
            ds = _dq._load(); mx_ = ds["matrix"]
            use1 = (q.get("v1") or ["0"])[0] == "1"; use2 = (q.get("v2") or ["0"])[0] == "1"; last = (q.get("not") or [""])[0]
            named = (q.get("key") or [""])[0]                    # A CASE BY ITS KEY (the key a dealt case carries, `not`'s word): that case if the world as held has it, else none
            names = [named.split("|")[0]] if named else _sp_names(ds); dealt = None
            parts, _pool = _candles.parts_of_eth("0")
            for tries in range(60):
                t = names[_rnd.randrange(len(names))]
                ck = ("wallcase", ds["mtime"], t)
                cc = _WALLCASES.get(ck)
                if cc is None:
                    M = _world.matrix(ds, "full", _dq.FLOOR, mx_["size"], int(mx_["starts"][0]), int(mx_["ends"][-1]), parts, ids=[t])   # the name's own candles over the kept history
                    cc = _tape.wall_cases(_tape.columns(M, M.m - 1, t)); cc["starts"] = M.starts; cc["ends"] = M.ends; _WALLCASES.put(ck, cc)
                cases = (cc["v1"] if use1 else []) + (cc["v2"] if use2 else [])
                if named:
                    cases = [c_ for c_ in cases if f"{t}|{c_['t']}|{c_['ver']}" == named]
                if not cases:
                    if named:
                        break
                    continue
                cs = cases[_rnd.randrange(len(cases))]; key = f"{t}|{cs['t']}|{cs['ver']}"
                if key == last and tries < 59:
                    continue
                dealt = {"ticker": t, "t0": int(cc["starts"][cs["t"]]) // 1_000_000, "t1": int(cc["ends"][cs["t"]]) // 1_000_000,   # the absorption candle as a stretch of moments (epoch ms): the chart lands on it
                         "dir": cs["dir"], "ver": cs["ver"], "hollow": cs.get("hollow", False), "key": key}; break
            self._reply(json.dumps({"case": dealt}).encode(), code=200)
        except Exception as e:
            self._error(e)

    # The chart QUIZ die (on the matrix, step 4c): /quiz?hzn=<size> deals a random S&P member at a random candle's end with a year of
    # history behind it and the horizon's candles after it, all while a member (the set's matrix, masked); /quiz?ticker=&cut=&hzn=
    # scores the round on the name's own candles (its last close inside the horizon if it stopped trading). The browser only jumps and shows.
    def _read_quiz(self):
        from urllib.parse import urlparse, parse_qs
        import random as _rnd
        q = parse_qs(urlparse(self.path).query)
        try:
            import numpy as _np
            import dataset_query as _dq
            import exchange_time as _XT
            import candles as _candles
            import world as _world
            ds = _dq._load(); mx_ = ds["matrix"]
            cal = _XT.Calendar.xnys()
            hz = (q.get("hzn") or ["21"])[0]                                    # the horizon: a count of candles of the kept size, laid forward from the cut
            if not hz.isdigit() or int(hz) < 1:
                raise ValueError("a quiz horizon is a count of candles: hzn=21")
            n_ = int(hz)
            parts, pool = _candles.parts_of_eth("0")
            ms_ = lambda t_: int(t_) // 1_000_000
            size = mx_["size"]
            whole = lambda ids=None, kind="sp500": _world.matrix(_dq._load(), kind, _dq.FLOOR, size, int(mx_["starts"][0]), int(mx_["ends"][-1]), parts, ids=ids)
            horizon = lambda cut_ns: _XT.forward(cal, cut_ns, n_, size, parts, pool)   # the moment the horizon ends: the next n whole candles of the kept size
            tk = (q.get("ticker") or [""])[0]
            if tk:                                                              # score
                cut_ns = int((q.get("cut") or ["0"])[0]) * 1_000_000
                M = whole([tk], "full")
                if not M.n:
                    raise ValueError("unknown ticker " + tk)
                px = M.vals("c", 0, M.m)[0]
                cut = M.before(cut_ns)
                fwd = M.before(horizon(cut_ns)); j = fwd; p1 = None
                while j > cut:
                    if px[j] == px[j]:
                        p1 = float(px[j]); break
                    j -= 1
                p0 = float(px[cut]) if cut >= 0 and px[cut] == px[cut] else None
                ret = (p1 / p0 - 1) if (p1 is not None and p0 is not None and p0 > 0) else 0.0
                after = _XT.forward(cal, int(M.ends[fwd]), 10, size, parts, pool)   # ten candles past the horizon's end: the reveal's window end
                self._reply(json.dumps({"ticker": tk, "cut": ms_(cut_ns), "hzn": hz, "ret": ret, "died": j < fwd, "last": ms_(M.ends[max(j, 0)]),
                                        "end": ms_(M.ends[fwd]), "after": ms_(after), "live": after >= int(mx_["ends"][-1])}).encode(), code=200)
                return
            M = whole(); dealt = None
            C = M.vals("c", 0, M.m)
            for _ in range(300):
                r = _rnd.randrange(M.n)
                cut = _rnd.randrange(M.m)
                cut_ns = int(M.ends[cut])
                year = M.before(_XT.back(cal, cut_ns, 12, "1M", parts, pool))  # a year of history: the candle ended by twelve months before the cut
                fwd = M.before(horizon(cut_ns))
                if year < 0 or fwd <= cut or int(M.ends[fwd]) > int(mx_["ends"][-1]) or horizon(cut_ns) > int(mx_["ends"][-1]):
                    continue
                if not (C[r, cut] == C[r, cut] and C[r, year] == C[r, year] and C[r, fwd] == C[r, fwd]):   # a member, priced, across the year and the horizon (masked: outside the set NaN)
                    continue
                dealt = {"ticker": M.ids[r], "cut": ms_(cut_ns), "hzn": hz}; break
            self._reply(json.dumps({"quiz": dealt}).encode(), code=200)
        except ValueError as e:
            self._reply(json.dumps({"error": str(e)}).encode(), code=400)
        except Exception as e:
            self._error(e)

    def _read_saved(self):   # the saved strategies, in name order, as the store holds them (library/saved_strategies.py: one writer spells every saved text, nothing respells it)
        try:
            self._reply(json.dumps(_saved_list()).encode(), code=200)
        except ValueError as ex:
            self._error(ex)

    def _read_lines(self):   # the saved lines, as /machines serves them, and the shipped ones removed (library/lines.py, 2026-11-04)
        import lines as _lines
        self._reply(json.dumps({"lines": _lines.served(), "removed": _lines.removed()}).encode(), code=200)

    def _read_mixes(self):   # the saved mixes, in name order (library/mix.py, 2026-10-24)
        import mix as _mix
        try:
            self._reply(json.dumps({"mixes": _mix.every()}).encode(), code=200)
        except ValueError as ex:
            self._error(ex)

    def _read_machines(self):   # WHAT EACH INDICATOR IS FED (2026-10-15, the registry's own answer - the page keeps no copy): {name: {reads: "c" (one series) | "bar" (whole candles), lines: its columns or null, line: whether it is a line (one value at each candle: a ratio's side can be it), source: whether it can also be another indicator's source line}}
        import indicators as _ind
        out = {}
        for name, (_ctor, kind, outs, bare, _measure) in _ind.REGISTRY.items():
            out[name] = {"reads": kind, "words": _ind.WORDS[name], "lines": None if (bare is not None or callable(outs)) else list(outs),   # a machine read by its bare output lists none; one whose outputs follow its numbers lists none either
                         "line": _ind.is_line(name), "source": _ind.is_source(name),
                         "params": [list(p) for p in _ind.PARAMS.get(name, [])]}   # words: the machine's own (indicators.WORDS, every machine has them, n where its number goes); the numbers it takes: (what each means, its usual value, its least) - indicators.PARAMS, the one place (2026-10-21)
        out[_ind.EACH] = {"reads": "c", "lines": None, "line": True, "source": True, "params": [], "leaves": dict(_ind.MEMBER_LEAVES), "says": _ind.EACH_WORDS}   # says: the words of a line read for each member, its line's words in the hole
        for k_ in ("place", "placed"):                     # A MEMBER'S PLACE AMONG ITS GROUP, AND HOW MANY HOLD ONE: one line as its input (the add row's 'on')
            out[k_] = {"reads": "c", "lines": None, "line": True, "source": True, "params": []}   # EACH (a line written for one name, made for every member): one line as its input, and the leaves a member has besides a name's
        import breadth as _br
        out[_br.NAME] = {"reads": "c", "lines": None, "line": True, "source": True, "universes": list(_br.KINDS), "params": [list(p) for p in _br.PARAMS]}   # A UNIVERSE'S LINE (2026-10-20): a line of its own, any one-series indicator can be of it
        import rank as _rk
        out["rank"] = {"reads": "c", "lines": None, "line": True, "source": True, "universes": list(_rk.KINDS)}   # A RANK IN A UNIVERSE (2026-10-21): of a line (the page lists the lines under 'on'); an average of it allowed
        import lines as _lines
        import dataset_query as _dqw
        out["_universes"] = dict(_dqw.UNIVERSE_WORDS)
        out["_language"] = _lines.served()   # THE SAVED LINES, EVERY ONE, AS THE MENUS READ THEM (2026-11-04); THE LANGUAGE'S TEMPLATES (2026-10-23): the treemap's measures that are the language's lines - each its spec, its words and its usual count (ONE WORD FOR ONE FACT, 2026-11-03): the page's presets, the chart's menu, a chip's words and a basket's measure read this one table
        self._reply(json.dumps(out).encode(), code=200)

    def _read_vocab(self):   # THE RULE EDITOR'S WORDS (2026-10-05): what a rule can say with an indicator, as the engine reads it (rule_strategy.vocabulary) - the browser keeps no copy
        from urllib.parse import urlparse, parse_qs
        import rule_strategy as _rs
        q = parse_qs(urlparse(self.path).query)
        try:
            if (q.get("subjects") or [""])[0]:              # WHAT EACH KIND OF SUBJECT TAKES (2026-11-04: nothing a person can select may be meaningless for its subject): every menu's set, each thing taken or not with its reason (library/subjects.py)
                import subjects as _subj
                self._reply(json.dumps(_subj.subjects()).encode(), code=200)
                return
            if (q.get("of_name") or [""])[0]:               # WHICH SETS HOLD THE CHART'S NAME (2026-11-04): the membership a run reads, said before the run
                import subjects as _subj
                self._reply(json.dumps(_subj.of_name(q["of_name"][0])).encode(), code=200)
                return
            if (q.get("group") or [""])[0]:
                self._reply(json.dumps({"group": _rs.group_word((q.get("s") or [""])[0])}).encode(), code=200)
                return
            if "add" in q:                                  # + k x LINE: may this line be added to the object, in the language's one answer (rules.add_refused) - the editor's add menu offers what it takes, greyed in its words
                import rules as _rl_a
                self._reply(json.dumps({"why": _rl_a.add_refused((q.get("s") or [""])[0], q["add"][0], (q.get("chart") or [None])[0] or None, (q.get("act") or [None])[0])}).encode(), code=200)
                return
            s_ = (q.get("s") or [""])[0]
            import rules as _rl_d
            try:
                drawn_ = _rl_d.drawn(s_)                     # WHERE THE LINE IS DRAWN (rules.drawn): on its input's pane, or one of its own
            except ValueError:
                drawn_ = "own"                               # a line the language refuses has its own pane, where it says why
            try:
                _ind_w = __import__("indicators")
                _ind_w.written(_ind_w.resolve(s_))
                try:
                    _ind_w.machine(_ind_w.resolve(s_))      # the one builder refuses a source that reads beyond the candles in words (BeyondCandles): the add of it would be refused as much as one the writer refuses
                except _ind_w.BeyondCandles:
                    raise
                except ValueError:
                    pass                                    # any other refusal is said where it is raised (the chart's reply), not a line the language does not write
                unwritten_ = None
            except ValueError as e_:
                unwritten_ = str(e_)                          # A LINE THE LANGUAGE DOES NOT WRITE (indicators.written, its one writer): the add of it would be refused, in these words
            self._reply(json.dumps({"words": _rs.vocabulary(s_, (q.get("chart") or [None])[0]), "drawn": drawn_, "unwritten": unwritten_, "said": _ind_w.spoken(s_)}).encode(), code=200)   # chart = the chart's security: what a line measures there
        except Exception as e:
            self._error(e)

    def _read_execution(self):   # A RULE'S EXECUTION CHOICES (2026-10-01): the editor asks the one rule (library/execution.panel_lines) which options a select offers, which are fixed, whether the unclear minute exists - the browser keeps no copy
        from urllib.parse import urlparse, parse_qs
        import execution as _exe
        q = parse_qs(urlparse(self.path).query)
        g = lambda k: (q.get(k) or [""])[0]
        try:
            if not g("rule"):
                raise ValueError("the execution's choices are a rule's: ask with rule=rule:<its spec>")
            import base64 as _b64, rules as _rl, rule_strategy as _rs   # THE STRATEGY CHIP (2026-10-03; each line its own, 2026-10-17): what each line can take comes from the rule itself - the lines whose swings end their candle, the lines with a level
            raw_ = g("rule")[5:]
            rule_ = json.loads(_b64.urlsafe_b64decode(raw_ + "=" * (-len(raw_) % 4)).decode("utf-8"))
            end_, lv_ = _rs.lines_facts(rule_, g("res"), (g("chart") or None))   # on the chart's candles: which words the rule reads on its own decides what can rest
            body_ = _exe.panel_lines(tuple(ln.get("exec") or "" for ln in rule_["buy"]), tuple(ln.get("exec") or "" for ln in rule_["sell"]), _rl.entering(rule_), rule_.get("unclear"), end_, lv_)
            self._reply(json.dumps(body_).encode(), code=200)
        except ValueError as e:                        # a rule the language refuses: said, the editor shows it
            self._reply(json.dumps({"error": str(e)}).encode(), code=400)
        except Exception as e:
            self._error(e)

    # The strategy registry's static facts (labels / flags / warm-ups) for the panel — the browser holds no strategy definitions
    def _read_strategies(self):
        import strategy as _eng
        try:
            self._reply(json.dumps(_eng.metadata()).encode(), code=200)
        except Exception as e:
            self._error(e)

    def _read_book(self):   # THE BOOK OF A UNIVERSE STRATEGY (2026-11-03): its taken trades as the fills that made them, per instrument (strategy.book_fills) - made when it is asked for, by the engine's child, and kept by what it read
        from urllib.parse import urlparse, parse_qs
        import strategy as _eng
        q = parse_qs(urlparse(self.path).query)
        try:
            B = _eng.book_fills((q.get("spec") or [""])[0], (q.get("res") or ["1D"])[0])
            self._reply(json.dumps({k: sorted(v) if k == "instruments" else v for k, v in B.items() if k != "key"}, default=str).encode(), code=200)   # the book; `key`, what its kept file was made from, is the file's own (strategy._book_kept holds it against the ask) and is on a book read from disk alone, never on one just made
        except ValueError as e:
            self._reply(json.dumps({"error": str(e)}).encode(), code=400)
        except Exception as e:
            self._error(e)

    # THE STRATEGY PANE'S RESULT (L3): the strategy run by the engine through the window end, its record accounted
    # (library/strategy.py; the panel and the chart draw the returned bt/ledger). Cached per config + dataset mtime.
    # /backtest?strategy=signal&t0=<ms>&t1=<ms>&res=1D&ticker&spec&col&exec&own&side | strategy=mix&name&mixv&...
    def _read_backtest(self):
        from urllib.parse import urlparse, parse_qs
        import strategy as _eng
        q = parse_qs(urlparse(self.path).query)
        job = (q.get("job") or [None])[0]                          # the backtest's job: bound so the engine's day loop ticks; a superseded run answers {aborted}
        import derivations
        try:
            cfg = _eng.asked(q)                                     # THE ASK AS THE RUN READS IT (strategy.asked): the one reading of a /backtest
            try:
                key, make = _eng.served(cfg)                   # A REPLY IS KEPT BY WHAT IT READ (strategy.served): the run's own key, the ask as normalized there (the warm-up and the window), what it reads beside the run - never the world file's version or a clamped end
                out = _BACKTESTS.reply(key, make)
            finally:
                derivations._progdone(job)
            self._reply(out, code=200)
        except Exception as e:
            self._error(e)

    # SPY drawdown episodes for the timeline bands — a server DERIVATION (SPY close -> peak/trough
    # periods), replacing the baked D.drawdowns (the browser only renders the bands). /drawdowns
    def _read_drawdowns(self):
        import derivations
        import dataset_query as _dq
        try:
            out = derivations.drawdowns(ds=_dq._load())
        except Exception as e:
            self._error(e)
            return
        self._reply(json.dumps({"drawdowns": out}).encode(), code=200)

    # COMPUTE PROGRESS: a concurrent poll (ThreadingHTTPServer) returning {done,total} for a running
    # derivation `job`, so the browser fills a REAL progress bar during a cold compute. /progress?job=
    def _read_progress(self):   # ONE POLL FOR EVERY JOB (the task layer): /progress?jobs=a,b,c -> {"jobs": {job: {done, total, at} | null}} - ours answered here, the rest asked of each child once (one proxied ask per child, every job at once); the old /progress?job= form answers one
        from urllib.parse import urlparse, parse_qs
        import derivations
        qq = parse_qs(urlparse(self.path).query)
        one = (qq.get("job") or [""])[0]
        jobs = [j for j in (qq.get("jobs") or [""])[0].split(",") if j] or ([one] if one else [])
        out = {j: derivations.get_progress(j) for j in jobs}
        missing = [j for j in jobs if not out[j]]
        if missing and _POOL is not None:      # not ours (cold minute fetches run here) -> a job lives in exactly ONE process, and the pool knows which
            at = collections.defaultdict(list)
            for j in missing:
                if _POOL.port_of(j) is not None:
                    at[_POOL.port_of(j)].append(j)
            for _cp, _js in at.items():
                try:
                    pj = json.loads(_hop(_cp, "/progress?jobs=" + ",".join(_js), self.asker, timeout=2).read() or b"{}")
                    for j, p in ((pj.get("jobs") or {}).items()):
                        if p:
                            out[j] = p
                except Exception:
                    pass
        if one and not (qq.get("jobs") or [""])[0]:
            self._reply(json.dumps(out.get(one) or {}).encode(), code=200)
        else:
            self._reply(json.dumps({"jobs": out}).encode(), code=200)

    def _read_lineages(self):   # THE LINEAGES IN FORCE AT A MOMENT (2026-10-30, library/lineage.py): /lineages?set=&win=&res=&cad=&b=<epoch ms> -> {b: the birth in force, lineages: [{id, name, n, since, node}]}; {computing, done, total} while the table builds in the background (asked again)
        from urllib.parse import urlparse, parse_qs
        import lineage as _ln
        q = parse_qs(urlparse(self.path).query)
        g1 = lambda k, d=None: (q.get(k) or [d])[0]
        try:
            win = g1("win") or "all"
            g = _ln.check({"g": "cluster", "set": g1("set", "sp500"), "window": win if win == "all" else int(str(win).lstrip("-")), "res": g1("res", "1D"), "cadence": g1("cad")})
            b = int(g1("b")) * 1_000_000
            T = _ln.table_async(g)
            if T is None:
                p = _ln.progress(g) or (0, 0)
                import derivations
                left = derivations.paced(("lineage table", json.dumps(g, sort_keys=True, default=str)), p[0], p[1]) if p[1] else None   # the time left at the pace the table's making kept, the server's
                self._reply(json.dumps({"computing": True, "done": int(p[0]), "total": int(p[1]), "left": left}).encode(), code=200)
                return
            born = _ln.born_at(g, b)
            rows = _ln.alive(g, b)
            self._reply(json.dumps({"b": (born // 1_000_000) if born is not None else None, "lineages": [{k_: v_ for k_, v_ in r_.items() if k_ != "members"} for r_ in rows]}).encode(), code=200)
        except ValueError as e:
            self._reply(json.dumps({"error": str(e)}).encode(), code=400)
        except Exception as e:
            self._error(e)

    def _read_superclusters(self):   # SUPERCLUSTERS AT A MOMENT (2026-10-28): the sets never apart in the top-level circles of any tree of the window, as they stand at the slot of their size holding the moment (library/groups.py `super`), each with the moment it became itself; the treemap's boxes are these sets, a box's header charts its recipe
        from urllib.parse import urlparse, parse_qs
        import groups as _g
        q = parse_qs(urlparse(self.path).query)
        g1 = lambda k, d=None: (q.get(k) or [d])[0]
        try:
            as_of, res = int(g1("as_of")), g1("res")
            grp = _g.check({"g": "super", "set": g1("set", "sp500"), "window": "all" if g1("window") == "all" else int(g1("window") or 0), "res": res})   # every window, all history too
            self._reply(json.dumps({"as_of": as_of, "sets": _g.sets_at(grp, as_of * 1_000_000)}).encode(), code=200)   # the sets at the last slot of the grouping's own candles begun before the moment: a cursor at a slot's start reads them as of that end (groups.sets_at)
        except ValueError as e:
            self._reply(json.dumps({"error": str(e)}).encode(), code=400)
        except Exception as e:
            self._error(e)

    def _read_ranking(self):   # THE RANKING A RANKED BASKET IS CUT FROM (2026-10-08): the universe's names on a close, by a measure, highest first - computed as of that close (library/selection.py); the treemap's ranked boxes are this list
        from urllib.parse import urlparse, parse_qs
        import selection as _sel
        q = parse_qs(urlparse(self.path).query)
        g = lambda k, d=None: (q.get(k) or [d])[0]
        try:
            cw = g("cw")
            rk = _sel.ranked(g("set", "sp500"), int(g("as_of")), g("measure"), g("window"), cw or None, g("res") or None, g("cwres") or None)   # as_of: a moment, epoch ms; window / cw: sizes (the calendar's units back from it); res / cwres: the candles they run over
            self._reply(json.dumps({"as_of": g("as_of"), "names": [t for t, _v in rk["order"]], "values": [v for _t, v in rk["order"]], "why": rk["why"]}).encode(), code=200)   # the names left unranked with the reading's reasons
        except ValueError as e:
            self._reply(json.dumps({"error": str(e)}).encode(), code=400)
        except Exception as e:
            self._error(e)

    # DERIVATIONS: values COMPUTED from the raw dataset (return, later RS/ranks/strategy),
    # single-source on the server, cached + versioned to the dataset. The browser consumes;
    # it never derives. /derive?name=return&set=sp500&i=<sessionIdx>&w=<windowLen>
    def _read_derive(self):
        from urllib.parse import urlparse, parse_qs
        import derivations
        q = parse_qs(urlparse(self.path).query, keep_blank_values=True)   # blanks kept: an EMPTY names= is an empty pool (a watchlist with no names), never the universe
        name = (q.get("name") or [""])[0]
        kind = (q.get("set") or [""])[0] or "sp500"
        floor = float((q.get("floor") or ["50000000"])[0] or "50000000")
        import dataset_query as _dq
        res = (q.get("res") or [""])[0] or _dq.SIZE          # the candle size the measure runs over (the kept world's until the pane carries one - step 4)
        eth = (q.get("eth") or ["0"])[0]                      # the parts of the trading day the candles lie in, as /candles takes it
        cw = (q.get("cw") or [""])[0] or None                 # the CROWD window (rscrowd alone): a size - who the peers are; absent = the default
        cwres = (q.get("cwres") or [""])[0] or None           # .. and its candle size (every window has one; absent = the measure's)
        job = (q.get("job") or [""])[0] or None
        names = [t for t in q["names"][0].split(",") if t.strip()] if "names" in q else None   # None = no names list (the set= universe); [] = an explicit empty list
        tier = (q.get("tier") or [""])[0] or None
        try:
            a, b = _stretch(q, res, eth)              # THE STRETCH [a, b) the measure runs over (moments): b as of, a given or laid from b by the signed window
            if name == "rankrows":                    # the List's general rows: universe (set) OR an explicit names list (watchlist); + the window's SPY-red-candle count (the rsred gate)
                rr = derivations.rankrows(kind, floor, res, a, b, names, job, eth, ds=_dq._load())
                self._reply(json.dumps({"name": name, "set": kind, "values": rr["rows"], "red": rr["red"], **_laid(res, a, b, eth)}).encode(), code=200)
                return
            if name == "marketrows":                  # the whole US market / one cap tier over the stretch (every name)
                out = derivations.marketrows(res, a, b, tier, eth, ds=_dq._load())
                self._reply(json.dumps({"name": name, **out, **_laid(res, a, b, eth)}).encode(), code=200)
                return
            if name == "offexrows":                   # off-exchange share: set / names / a cap tier's top-N (the accessor's flow columns)
                out = derivations.offexrows(kind, floor, res, a, b, names, tier, job, eth, ds=_dq._load())
                self._reply(json.dumps({"name": name, **out, **_laid(res, a, b, eth)}).encode(), code=200)
                return
            out = derivations.compute(name, kind, floor, res, a, b, job, cw=cw, eth=eth, cwres=cwres, ds=_dq._load())   # the pane's measures in the world as it stands (the tree reads the world as of the cursor's moment - one world for both)
            extra = {"spy": derivations.bench_ret("SPY", res, a, b, eth, ds=_dq._load())} if name == "return" else {}   # the legend's "SPY +x%" over the SAME stretch, beside the return measure it anchors
            import lines as _lines
            if not _lines.holds(name) and name not in derivations._METRICS and name not in derivations._WHOLE:
                import facts as _facts
                extra["signed"] = _facts.signed(name)             # a custom measure (a spec of the language): whether its colour centres on zero
        except ValueError as e:
            self._reply(json.dumps({"error": str(e)}).encode(), code=400)
            return
        except FileNotFoundError as e:
            self._no_dataset(e)
            return
        except Exception as e:
            self._error(e)
            return
        self._reply(json.dumps({"name": name, "set": kind, "values": out["values"], "why": out["why"], **extra, **_laid(res, a, b, eth)}).encode(), code=200)   # the reasons beside the values (facts.reading)

    # TERRITORY SCORES (2026-08-30: every treemap territory is an INSTRUMENT scored by the
    # same metric as its tiles — comove.group_scores). The partition is a structure's (set, res, win, b: the clustering window
    # the tree is grouped by; for the sector partition the tiling window itself - the set's names over it), each territory
    # measured over the measure window the server lays (b + a signed size, or a / b), at the measure's own size.
    # /gderive?name=<metric>&kind=<sector|tree|own>&set=&swin=<size>&sres=<size>&sb=<epoch ms>&b=<epoch ms>&win=<signed size>&res=<size>[&eth=]
    def _read_gderive(self):
        from urllib.parse import urlparse, parse_qs
        import comove as _cmv
        q = parse_qs(urlparse(self.path).query)
        g1 = lambda k, d=None: (q.get(k) or [d])[0]
        try:
            import dataset_query as _dq
            eth = g1("eth") or "0"
            res = g1("res") or _dq.SIZE
            a_, b_ = _stretch(q, res, eth)
            S = _struct(q, g1("set") or "sp500", eth)
            out = _cmv.group_scores(S, g1("kind") or "sector", g1("name") or "", a_, b_, res)
        except (ValueError, KeyError) as e:
            self._reply(json.dumps({"error": str(e)}).encode(), code=400)
            return
        except Exception as e:
            self._error(e)
            return
        self._reply(json.dumps({"name": g1("name") or "", "kind": g1("kind") or "", "how": out.get("_how"),   # how the territories took the measure (comove.group_scores): the legend's word (2026-11-03)
                                "undef": bool(out.get("_undef")), "values": ({} if out.get("_undef") else {k: v for k, v in out.items() if k != "_how"}), **_laid(res, a_, b_, eth)}).encode(), code=200)

    # THE WORLD TREE (world_hierarchy.md, 2026-09-01): the full measured hierarchy of a set at a size over a window -
    # recursive divisive clustering (raw at the root, parent-residual below) + the above-cut merge order per node (agg). The client
    # cuts the tree; the server measures it. /world?set=world&res=<size>&win=<size>&b=<epoch ms>[&prev=<the previously shown window's b, epoch ms>][&floor=&eth=]
    def _read_world(self):
        from urllib.parse import urlparse, parse_qs
        import comove as _cmv
        q = parse_qs(urlparse(self.path).query)
        g1 = lambda k, d=None: (q.get(k) or [d])[0]
        try:
            S = _struct(q, g1("set") or "world", g1("eth") or "0", "res", "win", "b")
            out = _cmv.world_tree(S)
            prev = g1("prev") or ""
            pb = int(prev) * 1_000_000 if prev.isdigit() else None
            if pb is not None:                       # CARRY, SERVER-SIDE (2026-09-02): the client names the previously shown window; the server says which node continues which
                out = dict(out, lineage=_cmv.world_lineage(S, pb), prevB=int(prev))   # a shallow copy: the cached tree object is never mutated
            import dataset_query as _dq
            _by = _dq._load()["by_t"]
            out = dict(out, b=S.b // 1_000_000, cad=S.cad, labels={t_: (_by.get(t_) or {}).get("label") for t_ in S.ids},   # b: THE MOMENT THE TREE SHOWN WAS BORN (2026-10-30) - the ask's own structure moment (the cursor's, or the end of the last cadence slot ended by it), never the cached tree's first asker's   # the tickers of the securities in the tree (ids inside, tickers on screen)
                       macro={m["t"]: _dq.macro_family(m) for m in _dq._load()["recs"] if _dq.macro_family(m)}, names=_cmv.cluster_names_resolved(S, pb), events=(_cmv.world_events(S, pb) if pb is not None else {}))   # the macro roster's families, every node's NAME + CHAIN (the registry: continuity from the previously shown window, 2026-09-07) and the EVENTS against that window ride with the tree; a shallow copy again
            hd = _cmv.held(S)                         # THE NAMES EACH CIRCLE HOLDS AT THE TREE'S MOMENT (comove.circle_names): a box's tiles are its own, its count every one under it - the names its click charts
            out = dict(out, held={nid: own for nid, (own, _whole) in hd.items()}, held_n={nid: len(whole) for nid, (_own, whole) in hd.items()},
                       groups=_cmv.circle_groups(hd))   # WHICH CIRCLES ARE GROUPS, by their own names and by every name under them (comove.circle_groups): a circle of one name has no line, and the page offers none
            self._reply(json.dumps(out).encode(), code=200)
        except (ValueError, KeyError) as e:
            self._reply(json.dumps({"error": str(e)}).encode(), code=400)
        except Exception as e:
            self._error(e)

    # WORLD NODE VALUES: the colour channel at node grain - each frontier node's composite return over the measure window the server
    # lays (mb + a signed size, or ma / mb) at the measure's own size, the same composite law as /gderive.
    # /wderive?set=&res=&win=&b=<epoch ms>&mb=<epoch ms>&mwin=<signed size>|&ma=<epoch ms>&mres=<size>&ids=r.0,r.1[&lens=&floor=&eth=]
    def _read_wderive(self):
        from urllib.parse import urlparse, parse_qs
        import comove as _cmv
        q = parse_qs(urlparse(self.path).query)
        g1 = lambda k, d=None: (q.get(k) or [d])[0]
        try:
            eth = g1("eth") or "0"
            S = _struct(q, g1("set") or "world", eth, "res", "win", "b")
            mres = g1("mres") or S.res
            am, bm = _stretch({"b": [g1("mb")], "win": [g1("mwin")], "a": [g1("ma")], "through": [g1("through")]}, mres, eth)
            ids = [s for s in (g1("ids") or "").split(",") if s]
            out = _cmv.world_node_values(S, ids, am, bm, mres, lens=g1("lens") or "raw")   # raw | world | parent: what the return is measured against
            self._reply(json.dumps({"values": out, **_laid(mres, am, bm, eth)}).encode(), code=200)
        except (ValueError, KeyError) as e:
            self._reply(json.dumps({"error": str(e)}).encode(), code=400)
        except Exception as e:
            self._error(e)

    # EGO neighbourhood: one focal name's crowd (corr-weighted peers) as of a cursor — the crowd
    # engine, single-source with rscrowd. /ego?ticker=NVDA&set=sp500&i=<sessionIdx>
    def _read_ego(self):
        from urllib.parse import urlparse, parse_qs
        import derivations
        q = parse_qs(urlparse(self.path).query)
        tk = (q.get("ticker") or [""])[0]
        kind = (q.get("set") or ["sp500"])[0]
        floor = float((q.get("floor") or ["50000000"])[0])
        import dataset_query as _dq
        b = int((q.get("b") or ["0"])[0]) * 1_000_000       # as of this moment (epoch ms)
        res = (q.get("res") or [""])[0] or _dq.SIZE
        look = (q.get("look") or [""])[0] or None             # the map's crowd window (a size: the calendar's unit back from the last candle); absent = the default
        try:
            out = derivations.ego_neighbors(kind, floor, tk, res, b, look, (q.get("eth") or ["0"])[0], ds=_dq._load())
        except Exception as e:
            self._error(e)
            return
        self._reply(json.dumps(out).encode(), code=200)

    def _read_own(self):   # THE PAGE'S MEMORY THROUGH THE DOOR - a read: the names its kept view holds at a security's place (kept=a,b), each under its record's id (dataset_query.own_name: a ticker, a name nobody carried, a machine with no world yet: as written)
        self._reply(json.dumps(own_reply(self.path)).encode(), code=200)

    # The live saved list — watchlist.txt (every watched name). The viz syncs from it at load so a
    # just-added name shows without a rebuild.
    def _read_watchlist(self):
        import dataset_query
        body = json.dumps({"names": dataset_query.watched()}).encode()   # each watched security under its record's id, once - never the lines' spellings (dataset_query.watched)
        self._reply(body, code=200)

    def _read_books(self):   # THE BOOKS (2026-09-24): every book under books/ with its state replayed from its ledger - read-only; the trader (app/trader.py) is the only writer
        self._reply(json.dumps(_books_view()).encode(), code=200)

    def _read_books_facts(self):   # THE COMMAND FACTS alone (the pane's each-second read while a command waits) - no broker word, no quote
        self._reply(json.dumps(_books_view(facts=True)).encode(), code=200)

    # Live IBKR portfolio snapshot (positions + stop orders) via Self-Service OAuth —
    # headless, no TWS. Fresh on every call — deliberately NO caching of account data.
    def _read_portfolio(self):
        if active_count() > 100:                 # leak tripwire, not a working limit (~12 threads healthy, ~30 under the suites): if the client lifecycle ever regresses, the dock says so within minutes instead of the machine silently saturating for hours (the 2026-08-24 incident ran invisible — no console, no log)
            self._reply(json.dumps(_said.refused(f"thread tripwire: {active_count()} threads alive — the server is leaking threads; restart it and investigate serve.py's IBKR client lifecycle")).encode(), code=200)
            return
        with _ib_lock:
            data = _portfolio()
        body = json.dumps(data).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _read_events(self):
        import events as _ev                      # the macro schedule (FOMC decisions + minutes, CPI, jobs, OpEx): viz/macro.json + the calendar, each row a moment - the panel lists, computes nothing
        import dataset_query as _dq
        try:
            fed = _events_served(_events_waits())
            with_id = lambda a: _ev.with_rows(a, lambda r: dict(r, id=_dq.holder_of(r.get("t") or "")))   # THE EVENTS FEED IS RESOLVED AT THE EDGE (2026-10-29): a ticker is not a security - each row names the id of the security holding its symbol today (None: no security holds it), so the page filters and charts by id; what a source's answer lacks travels untouched
            body = json.dumps({**fed, "earnings": with_id(fed["earnings"]), "divs": with_id(fed["divs"]), "macro": _ev.macro_schedule(XT.now_ns())}).encode()
            self._reply(body, code=200)
        except Exception as e:
            self._error(e)

    # Quarterly fundamentals rows (the earnings bars' diluted EPS + the anatomy): the QUARTERS store,
    # EDGAR XBRL, one source, announcement-driven freshness (viz/fundq.py).
    def _read_fin(self):
        from urllib.parse import urlparse, parse_qs
        q = parse_qs(urlparse(self.path).query)
        sid = (q.get("ticker") or [""])[0]
        try:
            if not sid:
                raise RuntimeError("no security")
            import fundq
            tk = _ticker_now(sid)
            body = json.dumps({"t": sid, **(fundq.quarters(tk) if tk else {"q": []})}).encode()   # ONE store logic (viz/fundq.py) shared with the events layer's EPS bars
            self._reply(body, code=200)
        except Exception as e:
            self._error(e)

    # Company guidance per earnings release (action + guided ranges), extracted by the local
    # LLM and source-verified — READ-ONLY cache view. Populating is a deliberate offline step
    # (python researchv2/guidance.py TICKER — ~2 min/release on CPU); an empty {} here simply
    # means nobody has run it for this name, and the viz shows no guidance line. No pretense.
    def _read_guidance(self):
        from urllib.parse import urlparse, parse_qs
        q = parse_qs(urlparse(self.path).query)
        sid = (q.get("ticker") or [""])[0]
        import fundq
        tk = _ticker_now(sid) if sid else None
        body = json.dumps({"t": sid, "g": fundq.guidance(tk) if tk else {}}).encode()
        self._reply(body, code=200)

    # Quarterly NET-INCOME ANATOMY (the Fund panel): operating income / interest / taxes /
    # "other" residual per quarter from EDGAR XBRL — other = NI − (OI − int − tax), so every
    # quarter SUMS to net income by construction; big |other| = one-times/non-operating (the
    # GEV Prolec gain, GOOG's investment gains). Cache-first, refetch after 7 days.
    def _read_fundamentals(self):
        from urllib.parse import urlparse, parse_qs
        q = parse_qs(urlparse(self.path).query)
        sid = (q.get("ticker") or [""])[0]
        try:
            if not sid:
                raise RuntimeError("no security")
            import fundq
            import datetime as _dt
            tk = _ticker_now(sid)
            rec = fundq.quarters(tk) if tk else {"q": []}   # the SAME store the EPS bars and P/E read — the anatomy rides in the same rows
            ann = fundq.latest_announcement(tk) if tk else ""
            newest = max((r.get("end") or "" for r in rec.get("q", [])), default="")
            gap = (_dt.date.fromisoformat(ann) - _dt.date.fromisoformat(newest)).days if (ann and newest) else 0
            body = json.dumps({"t": sid, "announced": ann or None,
                               "awaitingXbrl": bool(gap > 50),   # an announced quarter (ends ~2-6 weeks before its announcement) not yet in companyfacts
                               **rec}).encode()
            self._reply(body)
        except Exception as e:
            self._error(e)

    def _read_subsectors(self):
        # the curated map lives in library/data (its ONE home); the static handler below only serves
        # files beside serve.py, and the browser's boot fetch has a silent {} fallback — found 2026-08-23
        # when the restructure moved the file and every subsector consumer (own:rall's f3, rsub, subavg,
        # the client labels) quietly degraded rather than failing. Parity caught it (use3 false).
        import paths
        self._reply(paths.SUBSECTORS.read_bytes(), code=200)

    # Redirect the bare entry URL to a uniquely-versioned one so the browser can
    # NEVER serve a cached index.html (earlier preview-server loads cached it
    # without no-store, and no-store alone wasn't dislodging it). The unique ?v=
    # busts index.html; the page's data all comes from no-store JSON endpoints.
    def _to_the_page(self):
        self.send_response(302)
        self.send_header("Location", "/index.html?v=" + str(int(time.time() * 1000)))
        self.send_header("Content-Length", "0")
        self.end_headers()

    def _read_root(self):
        if self.path == "/":
            self._to_the_page()
            return
        super().do_GET()                                 # with a query: the folder's own page, as its file

    # The actual versioned page load triggers a sync; asset requests (the
    # viz/*.js scripts, favicon) are served straight. refresh() is cheap when data is current; the
    # lock serializes concurrent loads during a genuine refetch.
    def _read_page(self):
        if self.path == "/index.html":
            self._to_the_page()
            return
        with _refresh_lock:
            try:
                (None if _VERIFY or not asking.allowed() else refresh.main())    # a device's page is served what is held, and starts nothing; this computer's is non-blocking: starts the data worker if none runs, writes the derived status
            except Exception as e:
                refresh.note_error("page-load refresh", e)   # recorded in the status (the chip says FAILED + why), never swallowed
        body = _stamped_page(self.asker)                           # the page, stamped with its version and what answers the one asking
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def end_headers(self):
        # Never let the browser cache index.html or the endpoints, so a plain F5 always
        # shows the freshly-synced data instead of a stale cached copy.
        self.send_header("Cache-Control", "no-store, max-age=0, must-revalidate")
        self.send_header("Pragma", "no-cache")
        self.send_header("Expires", "0")
        if _LEAVING.is_set():                            # this server has left the port: the page's next ask opens a connection to the version that holds it
            self.send_header("Connection", "close")
        code, made, fell = getattr(self, "_ask_code", None) or (_CODE_NAME, _kept_made(), kept.FELL[0])   # EVERY REPLY NAMES THE CODE THAT MADE IT (2026-11-05, a landing the user never notices): the child's when it was forwarded, and how many kept runs that process has had to make whole
        self.send_header("X-Orchard-Code", code)
        self.send_header("X-Orchard-Made", str(made))
        self.send_header("X-Orchard-Fell", str(fell))   # how many kept stages that process found moved by what they read (kept.FELL): a stage falling at every ask is seen
        self.send_header("X-Orchard-Page-Current", _current_page())   # the version of the page the release answering serves: a page of another moves at its first rest
        if getattr(self, "_ask0", None) is not None:     # THE SERVER'S OWN TIME ON EVERY REPLY (2026-11-04): X-Ask-Work, what the ask cost its thread (ms, the child's when it was forwarded), and X-Ask-Ended, the moment it was ready to go: what the suite's waits spend and a cancel is judged by
            work, ended = self._ask_child or ((time.thread_time() - self._ask0[1]) * 1000, time.time())
            self.send_header("X-Ask-Work", "%.1f" % float(work))
            self.send_header("X-Ask-Ended", repr(float(ended)))
            if self.headers.get(asker.HOP):           # A FORWARDED ASK'S SPLIT, FOR THE WORKER'S RECORD (2026-11-07): this process's own wall, CPU, named waits, the time another ask ran beside it here
                beside_s, beside_of = _beside(self._ask_at, time.time(), threading.get_ident())
                self.send_header("X-Ask-Split", json.dumps({"pid": os.getpid(), "family": os.environ.get("ORCHARD_FAMILY") or "", "wall": round(time.perf_counter() - self._ask0[0], 3), "queued": round(self._ask_queued, 3),
                                                            "cpu": round(time.thread_time() - self._ask0[1], 3), "blocked": round(sum(self._ask_waits.values()), 3),
                                                            "beside": round(beside_s, 3), "beside_of": beside_of, **dict(zip(("cancelled", "stopped_ms"), self._ask_ended()))}))   # and how it ended: cancelled, its work stopped so long after the cancel (the worker's record holds both)
        self._replied = True                             # the reply has begun: a failure after this point closes the connection instead of answering twice
        super().end_headers()

    def log_message(self, *args):   # quiet
        pass

    def refusal_said(self, line):   # a request the door refused: its line in the server's own wire log (asker.Own says it once per peer and rule)
        _wire(line)


# THE READS, ONE TABLE: a GET's route and the Handler's method that answers it. Handler._get1 dispatches from this table and from nothing
# else, by the whole name (_family's rule): a route is here or it does not exist, and no name is reached by its beginning. Three things asked
# by GET are no route of it, each met in do_GET before the page's release is read (MET_FIRST): a heartbeat and a page's life - and the sign-in.
# EACH ROUTE STATES WHO IT ANSWERS (askers: one of asker.WHO_ANSWERED), here and in WRITES, judged at the door before the route
# is reached (Handler.askers): a route without the statement is no entry - the file does not load. THIS COMPUTER'S ALONE: the brokerage account
# and the books (their defs, their commands, what they hold), the machine's own asks of itself, its rings, and what stops or restarts it.
Read = collections.namedtuple("Read", "make askers")   # make: the Handler's method that answers; askers: who it answers
MET_FIRST = {
    "/ping": Read(Handler._ping, asker.A_DEVICE_TOO),
    "/life": Read(Handler._life_door, asker.A_DEVICE_TOO),
    "/sign-in": Read(Handler._read_sign_in, asker.A_STRANGER),
}
READS = {
    "/asks": Read(Handler._read_asks, asker.THIS_COMPUTER),
    "/wants": Read(Handler._read_wants, asker.THIS_COMPUTER),
    "/ring/video": Read(Handler._read_ring_video, asker.THIS_COMPUTER),
    "/ring": Read(Handler._read_ring, asker.THIS_COMPUTER),
    "/proving": Read(Handler._read_proving, asker.THIS_COMPUTER),
    "/edge": Read(Handler._read_edge, asker.A_DEVICE_TOO),
    "/slots": Read(Handler._read_slots, asker.A_DEVICE_TOO),
    "/cadences": Read(Handler._read_cadences, asker.A_DEVICE_TOO),
    "/words": Read(Handler._read_words, asker.A_DEVICE_TOO),
    "/calendar": Read(Handler._read_calendar, asker.A_DEVICE_TOO),
    "/window": Read(Handler._read_window, asker.A_DEVICE_TOO),
    "/fit": Read(Handler._read_fit, asker.A_DEVICE_TOO),
    "/datastatus": Read(Handler._read_datastatus, asker.A_DEVICE_TOO),
    "/members": Read(Handler._read_members, asker.A_DEVICE_TOO),
    "/candles": Read(Handler._read_candles, asker.A_DEVICE_TOO),
    "/strip": Read(Handler._read_strip, asker.A_DEVICE_TOO),
    "/gains": Read(Handler._read_gains, asker.A_DEVICE_TOO),
    "/indicators": Read(Handler._read_indicators, asker.A_DEVICE_TOO),
    "/profile": Read(Handler._read_profile, asker.A_DEVICE_TOO),
    "/setups": Read(Handler._read_setups, asker.A_DEVICE_TOO),
    "/wallcase": Read(Handler._read_wallcase, asker.A_DEVICE_TOO),
    "/quiz": Read(Handler._read_quiz, asker.A_DEVICE_TOO),
    "/saved": Read(Handler._read_saved, asker.A_DEVICE_TOO),
    "/lines": Read(Handler._read_lines, asker.A_DEVICE_TOO),
    "/mixes": Read(Handler._read_mixes, asker.A_DEVICE_TOO),
    "/machines": Read(Handler._read_machines, asker.A_DEVICE_TOO),
    "/vocab": Read(Handler._read_vocab, asker.A_DEVICE_TOO),
    "/execution": Read(Handler._read_execution, asker.A_DEVICE_TOO),
    "/strategies": Read(Handler._read_strategies, asker.A_DEVICE_TOO),
    "/book": Read(Handler._read_book, asker.A_DEVICE_TOO),
    "/backtest": Read(Handler._read_backtest, asker.A_DEVICE_TOO),
    "/drawdowns": Read(Handler._read_drawdowns, asker.A_DEVICE_TOO),
    "/progress": Read(Handler._read_progress, asker.A_DEVICE_TOO),
    "/lineages": Read(Handler._read_lineages, asker.A_DEVICE_TOO),
    "/superclusters": Read(Handler._read_superclusters, asker.A_DEVICE_TOO),
    "/ranking": Read(Handler._read_ranking, asker.A_DEVICE_TOO),
    "/derive": Read(Handler._read_derive, asker.A_DEVICE_TOO),
    "/gderive": Read(Handler._read_gderive, asker.A_DEVICE_TOO),
    "/world": Read(Handler._read_world, asker.A_DEVICE_TOO),
    "/wderive": Read(Handler._read_wderive, asker.A_DEVICE_TOO),
    "/ego": Read(Handler._read_ego, asker.A_DEVICE_TOO),
    "/own": Read(Handler._read_own, asker.A_DEVICE_TOO),
    "/watchlist": Read(Handler._read_watchlist, asker.A_DEVICE_TOO),
    "/books": Read(Handler._read_books, asker.THIS_COMPUTER),
    "/books/facts": Read(Handler._read_books_facts, asker.THIS_COMPUTER),
    "/portfolio": Read(Handler._read_portfolio, asker.THIS_COMPUTER),
    "/events": Read(Handler._read_events, asker.A_DEVICE_TOO),
    "/fin": Read(Handler._read_fin, asker.A_DEVICE_TOO),
    "/guidance": Read(Handler._read_guidance, asker.A_DEVICE_TOO),
    "/fundamentals": Read(Handler._read_fundamentals, asker.A_DEVICE_TOO),
    "/subsectors.json": Read(Handler._read_subsectors, asker.A_DEVICE_TOO),
    "/": Read(Handler._read_root, asker.A_DEVICE_TOO),
    "/index.html": Read(Handler._read_page, asker.A_DEVICE_TOO),
}


# A GET CHANGES NOTHING (2026-12-20; a link on any web page may open the app - the door lets a top-level navigation by - so a GET that
# changed something was a change any page could make: GET /cancel stopped the user's work). WHETHER AN ASK CHANGES SOMETHING is one fact of its
# route and its method, defined here alone: a POST of a route of this table - it writes a kept thing, stops a job, arms the exit, marks
# the server to leave or restarts the machine, or appends a command for the trader. do_POST dispatches from this table and from nothing
# else, so a write's method is reached by POST alone; do_GET answers a route of it that has no read of its own 405 before anything else
# reads the request; a route that has (its name read by GET: the saved list, the ring) is read by GET and written by POST. A read that
# keeps what it derived (a kept derivation, a memo, a cache of the vendor's facts keyed by what it read) or a log of the asks changes
# nothing of the user's in this sense: it is a read. The rig (_writes_selftest) walks this table and READS on a real server.
# Where a write from a page of another version goes (the door, Handler._door):
ANSWERING = "the release answering"          # what a page says of itself, taken whatever the page's version
PAGES_RELEASE = "the page's release"         # the page's own work, where it runs (every read goes there too)
CURRENT = "the current version's alone"      # a write of the store or the machine: from another version's page, never made (the page reloads)
Write = collections.namedtuple("Write", "make goes read askers changes")   # make: the Handler's method that makes the change; goes: where another version's page's write goes; read: whether the route's name is also a read (GET); changes: below


# WHAT A BOOK TRADES BY IS CHANGED ON THIS COMPUTER ALONE. A write a device may ask states the saved things its words name - (kind, name), the
# name as its store writes it, a rename's both - and a device's is refused at do_POST when a book reads one of them (books.refuse_if_read: the
# books layer's own fact). A write that is this computer's alone states None: it is never asked.
def _changes_saved(q):
    import saved_strategies as _ss
    return [("strategy", _ss.named((q.get("name") or [""])[0]))]


def _changes_line(q):
    return [("line", (q.get("key") or [""])[0])]


def _changes_mix(q):
    import mix as _mix
    return [("mix", _mix.named((q.get(w) or [""])[0])) for w in ("name", "from") if w == "name" or w in q]


def _changes_nothing_saved(q):
    return []


WRITES = {
    "/landing": Write(Handler._landing, CURRENT, False, asker.THIS_COMPUTER, None),                 # the supervisor's: the port between two versions
    "/ring/video": Write(Handler._write_ring_video, CURRENT, True, asker.THIS_COMPUTER, None),      # the machine's recorder's screen segment (read back by GET)
    "/ring": Write(Handler._write_ring, ANSWERING, True, asker.THIS_COMPUTER, None),                # a frame the page recorded of itself (read back by GET)
    "/bye": Write(Handler._write_bye, ANSWERING, False, asker.THIS_COMPUTER, None),                 # the page's goodbye: the exit fuse armed
    "/cancel": Write(Handler._write_cancel, PAGES_RELEASE, False, asker.A_DEVICE_TOO, _changes_nothing_saved),        # a job stopped (the task system's cancel)
    "/admin/relaunch": Write(Handler._write_relaunch, CURRENT, False, asker.THIS_COMPUTER, None),   # the machine restarted
    "/account/cmd": Write(Handler._write_account_cmd, CURRENT, False, asker.THIS_COMPUTER, None),   # a command for the account layer
    "/books/new": Write(Handler._write_books_new, CURRENT, False, asker.THIS_COMPUTER, None),       # a book written
    "/books/cmd": Write(Handler._write_books_cmd, CURRENT, False, asker.THIS_COMPUTER, None),       # a command for the trader
    "/saved": Write(Handler._write_saved, CURRENT, True, asker.A_DEVICE_TOO, _changes_saved),                 # a saved strategy saved or deleted (the list read by GET)
    "/lines": Write(Handler._write_lines, CURRENT, True, asker.A_DEVICE_TOO, _changes_line),                 # a saved line saved or deleted (the lines read by GET)
    "/mixes": Write(Handler._write_mixes, CURRENT, True, asker.A_DEVICE_TOO, _changes_mix),                 # a saved mix saved, renamed or deleted (the mixes read by GET)
    "/watchlist": Write(Handler._write_watchlist, CURRENT, True, asker.THIS_COMPUTER, None),        # a name watched or not (the watchlist read by GET)
    "/sign-in": Write(Handler._write_sign_in, ANSWERING, True, asker.A_STRANGER, _changes_nothing_saved),            # a password given: a session begun (its page read by GET)
    "/sign-out": Write(Handler._write_sign_out, ANSWERING, False, asker.A_DEVICE, _changes_nothing_saved),           # a device's session ended
}


def _stated(*tables):
    """Every route of the tables states who it answers, in one of the ways there are (asker.WHO_ANSWERED), and every
    write a device may ask which saved things it changes - else the file does not load."""
    for table in tables:
        for route, r in table.items():
            if r.askers not in asker.WHO_ANSWERED:
                raise TypeError("the route %s does not state who it answers: %r" % (route, r.askers))
            if isinstance(r, Write) and r.askers != asker.THIS_COMPUTER and not callable(r.changes):
                raise TypeError("the write %s answers a device and does not state which saved things it changes: %r" % (route, r.changes))


_stated(MET_FIRST, READS, WRITES)


def _free_port(port):
    """Kill anything already listening on `port` so launch.bat ALWAYS starts ONE
    fresh server running the current code. Stale instances can otherwise stack
    (SO_REUSEADDR) and silently serve old data. Windows; best-effort, never fatal."""
    import subprocess
    for p_ in procs.port_owners(port):
        procs.end(p_)


def _open_browser(url):
    """Open in the user's NORMAL browser profile. This used to force an InPrivate/incognito
    window against stale-cache serving (the 'still shows the 26th' headache) — but the real
    fix has since landed at the right layer (end_headers sends no-store on EVERYTHING, plus
    the ?v= cache-bust), and the InPrivate crutch had a real cost: private-window localStorage
    is WIPED when the window closes, so the saved view could never survive a launch.bat
    restart (2026-08-27: the view came back at its defaults). Normal profile = the view
    persists across restarts; freshness is the server's job now, not the window mode's."""
    webbrowser.open(url)


_RELOAD_EXIT = 3                                      # worker -> supervisor exit code meaning "code changed, respawn me on the new version"
import proving as _proving


def _code_times():
    """Every app/ and library/ .py file the app can run, with its modification time now - the code on disk at one look."""
    d = {}
    for dd in (HERE, HERE.parent / "library"):
        for f in dd.glob("*.py"):
            try:
                d[f.resolve()] = f.stat().st_mtime_ns
            except OSError:
                pass
    return d


_CODE_TIMES = _code_times()                           # THE CODE THIS PROCESS LOADED, read once at its load (2026-11-02): the reload watch starts from these times and the stamp names them
_CODE_STAMP = _proving.code_stamp(HERE.parent)        # the code this process runs, named at its start (proving.code_stamp)


def _name_release(commit):
    """The release this process is, named as a server is born (main): its commit, and its commit with its files' times - what a reply says made it."""
    global _CODE_COMMIT, _CODE_NAME
    _CODE_COMMIT = commit or "no commit"
    _CODE_NAME = "%s %s" % (_CODE_COMMIT, _CODE_STAMP)


_name_release(None)                                   # a process that serves nothing is no release


def _kept_made():
    """How many kept runs this process has made whole."""
    return kept.MADE[0]


READ_GRACE = 15.0   # s a pending reload waits for in-flight READS to drain before going ahead anyway
SUP_GRACE_S = 120.0  # s a kept server waits for the next supervisor: the keeper starts one at once, so this much silence means Orchard was closed


def _writes_in_flight():
    """Work a reload must NEVER cut: file writes — a refresh (data files), a saved-list POST, a
    minute-cache append (a per-ticker minute lock is held exactly while /candles or
    /derive?name=offexrows may be writing the minute store). Reads are not here: a GET that is computing or
    streaming is idempotent — the browser simply asks again — so reads only DELAY a reload
    (READ_GRACE), never veto it. The old gate waited for `active == 0`, i.e. for reads too, and a
    continuously-polled slow endpoint (the Portfolio dock's /portfolio against IBKR's gateway in
    its Sunday maintenance window: dozens of hung HTTPS calls) meant that moment never came — the
    reloader sat dead for hours and two server changes silently never went live (2026-08-17)."""
    with _hb_lock:                                    # the page-load pass (_refresh_lock) writes no data any more, only the status, whole or not at all: the refresh is its own process (2026-11-04); counting it held a server that had left its port for as long as a cold status took (2026-11-06, the landing rig)
        if _hb["posts"] > 0:
            return True
    with _min_locks_guard:
        return any(l.locked() for l in _min_locks.values())


def _reload_watch(server):
    """Worker-side auto-reload: watch every repo .py the app can run — app/ + library/, imported or
    not — and when a change has SETTLED (a half-written save must not trigger) and no WRITE is in
    flight (reads may only delay it, see _writes_in_flight), exit with _RELOAD_EXIT so the pid-stable
    supervisor respawns us on the new code — same tracked parent, same port; the fresh worker spawns a
    fresh compute child, so the PAIR reloads as one unit. The watch domain is the CODE, not the import
    graph: modules only the COMPUTE CHILD imports (comove.py once /world proxied) were
    invisible to an imported-modules watch — the child served stale code forever (found 2026-09-01).
    Replaces the old 'detached child taskkills the parent' scheme, which churned pids and orphaned
    processes under an external process manager (the --no-reload / stale-code debt)."""
    me = Path(__file__).resolve()
    root = str(me.parent.parent)

    def snap():
        d = {}
        fs = {me}
        for dd in (me.parent, me.parent.parent / "library"):
            fs.update(f for f in dd.glob("*.py"))
        for mod in list(sys.modules.values()):
            f = getattr(mod, "__file__", None)
            if f and f.endswith(".py") and f.startswith(root):
                fs.add(Path(f))
        for p in fs:
            try:
                d[p] = p.stat().st_mtime_ns
            except OSError:
                pass
        return d

    base = snap()
    base.update({f: t for f, t in _CODE_TIMES.items() if f in base})   # THE RELOAD WATCH STARTS FROM THE CODE THE PROCESS LOADED (2026-11-02): a file changed between the load and this first look is a change (a server ran the code before two edits made 2 s after its start, its watch blind to them - its baseline had taken their new times)
    world_of = None                                  # the world's version, read here only where it matters (a proving instance), and in the loop: a module that cannot be imported this second (an edit half made) must not end the reload watch, or the worker never reloads again (2026-11-04: dev stood two hours on three dead children)
    if XT.frozen():
        def world_of():
            import world as _w_
            import dataset_query as _dq_
            return _w_.version(_dq_.SIZE, _dq_.SET)
    try:
        world_was = world_of() if world_of else None
    except Exception:
        world_was = None   # A PROVING INSTANCE STANDS ON ONE WORLD (2026-10-31): rebuilt, it starts again at the new world's moment
    pending = None
    reads_since = None                               # when we first started waiting on in-flight reads for THIS reload
    while True:
        time.sleep(2)
        try:
            moved = world_was is not None and world_of() != world_was
        except Exception:
            moved = False
        if moved and not _writes_in_flight():
            print("the world was rebuilt - a proving instance starts again at its new moment.")
            os._exit(_RELOAD_EXIT)
        cur = snap()
        changed = {p for p, t in cur.items() if p in base and base[p] != t}
        for p, t in cur.items():
            base.setdefault(p, t)                    # modules imported after start join the baseline quietly
        if not changed:
            pending = None
            reads_since = None
            continue
        if pending != cur:                           # first sighting (or still being written): wait one more tick
            pending = cur
            continue
        if _writes_in_flight():
            continue                                 # never cut a write; re-check next tick
        with _hb_lock:
            reads = _hb["active"] > 0
        if reads:
            reads_since = reads_since or time.time()
            if time.time() - reads_since < READ_GRACE:
                continue                             # let reads drain — bounded, so a polled slow endpoint can't veto the reload forever
            print(f"reloading with {_hb['active']} read request(s) still in flight (waited {READ_GRACE:.0f}s; reads are idempotent).")
        print("code changed on disk (" + ", ".join(sorted(p.name for p in changed)) + ") - reloading the worker.")
        os._exit(_RELOAD_EXIT)                        # straight out, NO server.shutdown() first: shutdown() releases the main thread to finish exiting 0, and whoever exits first names the process code — the supervisor read such a 0 as "deliberate exit" and followed the worker down (flight recorder 2026-09-01 20:30:40, a coin-flip race every reload since the scheme shipped). Process death closes the socket; the respawn's _free_port covers any straggler.


def _orphan_guard(sup_pid, server):
    """Worker-side leak backstop: if the supervisor dies for ANY reason — including a hard kill that
    runs no cleanup handlers — stop serving, so we can never linger as an orphan holding the port. A server the supervisor keeps across its own restart
    (ORCHARD_SUP_FILE, 2026-11-05: 24 of 168 commits changed supervisor.py, each ended the server the user reads) reads whose pid stands in that file, and goes only when nobody has stood there for SUP_GRACE_S."""
    pidfile = os.environ.get("ORCHARD_SUP_FILE")
    gone = None
    while True:
        time.sleep(1)
        who = sup_pid
        if pidfile:
            try:
                who = procs.heard(fileio.read_text(pidfile)) or sup_pid   # THE LANDING'S ONE TRANSITION (procs.starter): a file a supervisor of the code before wrote names it bare - the one that started us stands for it; deleted with starter's bare read
            except OSError:
                who = None
        if procs.running(who):
            gone = None
            continue
        gone = gone or time.time()
        if not pidfile or time.time() - gone >= SUP_GRACE_S:
            print("supervisor gone - worker exiting so nothing is left listening.")
            os._exit(0)


def _watchdog(server):
    """Auto-exit when the browser is gone, so launch.bat leaves nothing dangling.
    Exit when the /bye fuse expires (tab closed) or on prolonged heartbeat silence
    (150s — safely above Chrome/Edge's 1-per-minute background-tab timer throttle),
    or if the browser never connects at all within 5 min. Never exits while a
    request/refresh is in flight (a killed write must never be cut).
    A big gap between loop ticks means the machine slept — grace, not exit."""
    prev = time.time()
    while True:
        time.sleep(5)
        now = time.time()
        with _hb_lock:
            if now - prev > 30:                  # woke from sleep: let the browser resume its timers
                _hb["last"] = now
                _hb["bye"] = None
            prev = now
            busy = _hb["active"] > 0 or _refresh_lock.locked()
            gone = ((_hb["bye"] is not None and now > _hb["bye"])
                    or (_hb["seen"] and now - _hb["last"] > 150)
                    or (not _hb["seen"] and now - _hb["started"] > 300))
        if gone and not busy:
            print("browser closed - shutting down.")
            server.shutdown()
            return


def _adopt_running(opt):
    """A launch that finds a HEALTHY Orchard already serving THIS repo on PORT adopts it instead of
    killing it (2026-09-02: a preview-tool server and launch.bat fought for the port — each worker's
    boot killed the other's listener, both crash-looped for a minute, and the page fetched into the
    flap: "world tree: TypeError: Failed to fetch"). The reloader keeps a running server on current
    code and the refresher keeps its data fresh, so a second server adds nothing. A listener that does
    not answer as Orchard-for-this-repo (a hung straggler, another app) still gets kill-and-replace."""
    import urllib.request
    try:
        r = urllib.request.urlopen(f"http://127.0.0.1:{PORT}/ping", timeout=2)
        here = r.headers.get("X-Orchard")
    except Exception:
        return False
    if here != str(HERE):
        return False
    print(f"Orchard already serving http://localhost:{PORT}/ from {HERE} - adopting it, not starting a second one.")
    if "--open" in opt:
        _open_browser(f"http://localhost:{PORT}/index.html?v={int(time.time() * 1000)}")
    return True


def _one_door_selftest(chk):
    """AN ERROR LEAVES THE SERVER BY ONE DOOR, read from this file's tree: a reply that can be of status 500 or more is written by Handler._error
    alone (its code a parameter there), a status is sent unread from a number only where a child's or a release's own reply is relayed
    (_forwarded, _relay_life, _routed_write) and in the reply path itself - so no route, catch or wait writes a failure's words its own way, cut or unmarked."""
    import ast
    tree = ast.parse(Path(__file__).read_text(encoding="utf-8"))
    up = {c: n for n in ast.walk(tree) for c in ast.iter_child_nodes(n)}

    def home(n):
        while n in up:
            n = up[n]
            if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)):
                return n.name
        return None

    def codes(c):
        if c is None:
            return {200}
        if isinstance(c, ast.Constant) and isinstance(c.value, int):
            return {c.value}
        if isinstance(c, ast.IfExp):
            return codes(c.body) | codes(c.orelse)
        return None                                                     # a number read at run time
    stray = []
    for n in ast.walk(tree):
        if not (isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)):
            continue
        if n.func.attr == "_reply":
            kw = [k.value for k in n.keywords if k.arg == "code"]
            got = codes(kw[0] if kw else (n.args[1] if len(n.args) > 1 else None))
            if (got is None or max(got) >= 500) and home(n) != "_error":
                stray.append((n.lineno, home(n), "_reply"))
        elif n.func.attr in ("send_response", "send_error") and n.args:
            got = codes(n.args[0])
            if got is None and home(n) not in ("send_response", "_reply", "_forwarded", "_relay_life", "_routed_write"):
                stray.append((n.lineno, home(n), n.func.attr))
            elif got is not None and max(got) >= 500:
                stray.append((n.lineno, home(n), n.func.attr))
    chk("AN ERROR LEAVES THE SERVER BY ONE DOOR (Handler._error): no other line of serve.py writes a reply of status 500 or more - a route's catch, the handler's own catch, a wait's 503 - so every failure's words are whole and say transient where their class does",
        not stray, stray)


def _rig_stretch(chk):
    """A forward window read through a moment, by hand, at the size the dataset is served at (the rule is one at every size: each
    expectation is read off that size's own candles): '+1' from a candle's start is that candle; read through a moment inside it (the data
    reaching halfway to that moment, a stub) it ends where the data reaches; read through a moment past its end it is whole; a
    trailing window or two moments with through are refused; a window beginning past the reach is refused."""
    import datetime
    import candles as _candles
    import dataset_query as _dq
    import exchange_time as _XT
    cal, (parts, pool), res = _XT.Calendar.xnys(), _candles.parts_of_eth("0"), _dq.SIZE
    b = _XT.forward(cal, int(datetime.datetime(2026, 11, 9, tzinfo=datetime.timezone.utc).timestamp()) * 10**9, 1, res, parts, pool)   # a candle's end: the next one's start
    e = _XT.forward(cal, b, 1, res, parts, pool)                       # that next candle's end
    through = (b + e) // 2 // 10**6 * 10**6
    reach = (b + through) // 2 // 10**6 * 10**6
    was = _candles.known_by
    _candles.known_by = lambda t: ((min(t, reach) if t < e else t), None)   # the data reaches halfway to the moment inside the candle, every candle before it whole
    said = lambda q: (lambda: _stretch({k: [v] for k, v in q.items()}, res, "0"))
    ms = lambda t: str(t // 10**6)
    def out(f):
        try:
            return f()
        except ValueError as ex:
            return "refused: " + str(ex)[:40]
    try:
        whole = out(said({"b": ms(b), "win": "+1"}))
        so_far = out(said({"b": ms(b), "win": "+1", "through": ms(through)}))
        past = out(said({"b": ms(b), "win": "+1", "through": ms(e + 86400 * 10**9)}))
        back = out(said({"b": ms(e), "win": "-1", "through": ms(e + 86400 * 10**9)}))
        two = out(said({"a": ms(b), "b": ms(e), "through": ms(e + 86400 * 10**9)}))
        _candles.known_by = lambda t: (min(t, b - 10**9), None)              # the data reaching only the moment before the candle
        before = out(said({"b": ms(b), "win": "+1", "through": ms(through)}))
    finally:
        _candles.known_by = was
    chk("A FORWARD WINDOW READ THROUGH A MOMENT: the candle whole without it, so far through a moment inside it (to where the data reaches then), whole through a moment past its end; refused on a trailing window, on two moments, and when the window begins past the reach",
        whole == (b, e) and so_far == (b, reach) and past == (b, e) and str(back).startswith("refused") and str(two).startswith("refused") and str(before).startswith("refused"),
        (res, whole, so_far, past, back, two, before))


def _asked_rig(chk):
    """THE SERVER RUNS ONLY WHEN ASKED TO: its table read for every starter's words and for words it does not know; the reading before it
    reproduced in a stand-in (--compute, --worker, --no-reload tested by `in`, the reloading parent when none matched)."""
    def reading(argv):
        try:
            return _modes.read(argv, MODES)
        except _modes.Refused as r:
            return "refused: %s" % r
    old = lambda argv: "--compute" if "--compute" in argv else "--worker" if "--worker" in argv else "--no-reload" if "--no-reload" in argv else "--reload"
    fell = (["--bogus"], ["8770"], ["8770", "--verfy"], [])
    refused_ = fell + (["8770", "--worker", "--open"], ["8770", "--worker", "--no-reload"], ["--compute"], ["8770", "--worker", "8771"], ["--selftest", "--verify"])
    chk("THE SERVER RUNS ONLY WHEN ASKED TO: an unknown word, a port alone, a mangled flag, no word, an option of another mode, two modes - each refused and named; "
        "the reading before started the reloading parent on the first four",
        all(str(reading(a)).startswith("refused") for a in refused_) and all(old(a) == "--reload" for a in fell) and "'--verfy' is not a word --worker knows" in reading(["8770", "--worker", "--verfy"]),
        [(a, reading(a)) for a in refused_ if not str(reading(a)).startswith("refused")])
    starters = {"the supervisor's server": ["8770", "--worker", "--front", "8770"],
                "a landing's release": ["8761", "--worker", "--compute-off", "--front", "8770"], "a suite's server": ["0", "--verify", "--no-reload"],
                "a compute child": ["--compute", "51234"], "a preview": ["8770", "--reload", "--open"]}
    want = {"the supervisor's server": ("--worker", {"port": 8770, "--front": 8770}),
            "a landing's release": ("--worker", {"port": 8761, "--compute-off": True, "--front": 8770}), "a suite's server": ("--no-reload", {"port": 0, "--verify": True}),
            "a compute child": ("--compute", {"port": 51234}), "a preview": ("--reload", {"port": 8770, "--open": True})}
    chk("...and every starter's words read to its mode and options: the supervisor's, a landing's, a suite's (port 0 kept), a compute child's, a preview's",
        all(reading(starters[k]) == want[k] for k in starters), {k: reading(v) for k, v in starters.items() if reading(v) != want[k]})
    _m, parent = reading(["8770", "--reload", "--verify", "--open", "--front", "8771"])
    worker_ = {k: v for k, v in parent.items() if k != "--open"}
    chk("...the reloading parent's worker says its own sentence: the parent's options but --open, read back whole", reading(_modes.write("--worker", worker_, MODES)) == ("--worker", worker_),
        _modes.write("--worker", worker_, MODES))


def _rig_making_alone(chk, started):
    """A MAKING DOES NOT SHARE ITS PROCESS WITH THE USER'S OTHER ASKS: the pool's choice on members made by hand with the machine's makings handed
    in, then two real engine children - one making a rigged slow run under its turn, a light ask beside it."""
    import http.client
    import subprocess
    import scratch
    hm = _Pool(lambda family: (started.append(family), (9300 + len(started), None))[1], 2)
    hm.add("engine", 1, ready=True, pid=101)
    hm.add("engine", 2, ready=True, pid=102)
    making_ = set()
    hm.making = lambda: making_
    run_w, light_w = _work_key("/backtest?strategy=signal&spec=big&res=1D&job=a"), _work_key("/backtest?strategy=signal&spec=light&res=1D&job=b")
    p_run = hm.take("engine", run_w, "j-run")
    making_.add(100 + p_run)
    p_light = hm.take("engine", light_w, "j-light")
    p_same = hm.take("engine", run_w, "j-same")
    hm.give(p_light, "engine", light_w, "j-light")
    p_light2 = hm.take("engine", light_w, "j-light2")
    chk("A MAKING DOES NOT SHARE ITS PROCESS WITH THE USER'S OTHER ASKS: a member making a run (the machine's count names its process) is given no other work - a light ask goes to another, "
        "and so does the light work's next ask though the making member is idle of it; an ask of the very work it makes, which waits for that same run, stays with it",
        p_light != p_run and p_same == p_run and p_light2 == p_light, (p_run, p_light, p_same, p_light2))
    n0 = len(started)
    h1 = _Pool(lambda family: (started.append(family), (9400 + len(started), None))[1], 1)
    h1.add("engine", 1, ready=True, pid=101)
    h1.making = lambda: {101}
    p_at_cap = h1.take("engine", light_w, "j-cap")
    chk("...at the cap, every member making: one more is started at once and the light ask goes to it - the cap counts no making member",
        p_at_cap != 1 and started[n0:] == ["engine"], (p_at_cap, started[n0:]))
    tmp = Path(scratch.folder(prefix="orchard-making-alone-"))
    script = ("import sys, os, time, json; port = sys.argv[1]; sys.argv = [sys.argv[0], '--compute', port]; sys.path.insert(0, %r)\n"
              "import serve, strategy as S, derivations as D; from pathlib import Path\n"
              "def make():\n    open(%r, 'a').write('made\\n')\n    for k in range(40):\n        D.tick(k, 40); time.sleep(0.15)\n    return ([('SLOW', [{'t_end': 1}])], None, '1D')\n"
              "def served(cfg):\n    if cfg['spec'] == 'slow':\n        return ('slow',), lambda: {'made': S._shared_run(('rig-slow',), Path(%r), make)[0][0][0], 'pid': os.getpid()}\n"
              "    return ('kept', cfg['spec']), lambda: {'kept': cfg['spec'], 'pid': os.getpid()}\n"
              "S.served = served\nserve._serve_compute(int(port))\n") % (str(HERE), str(tmp / "made.txt"), str(tmp / "run_rigslow.json"))

    def _spawn_rigged(family):
        s_ = socket.socket()
        s_.bind(("127.0.0.1", 0))
        cport = s_.getsockname()[1]
        s_.close()
        return cport, subprocess.Popen([sys.executable, "-c", script, str(cport)], env=dict(os.environ, ORCHARD_SUP_PID=procs.said(procs.me()), ORCHARD_FAMILY=family),
                                       cwd=str(HERE), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    rm = _Pool(_spawn_rigged, 4)
    rm.start("engine")
    rm.start("engine")
    t0 = time.time()
    while time.time() - t0 < 60 and not all(m[2] for m in rm._members["engine"]):
        time.sleep(0.2)
    got = {}

    def _ask(name, port, path):
        t_ = time.perf_counter()
        c_ = http.client.HTTPConnection("127.0.0.1", port, timeout=120)
        c_.request("GET", path)
        got[name] = (json.loads(c_.getresponse().read()), time.perf_counter() - t_)
        c_.close()
    try:
        slow = "/backtest?strategy=signal&spec=slow&res=1D&t0=1&t1=2"
        p_s1 = rm.take("engine", _work_key(slow), "j-s1")
        th1 = Thread(target=_ask, args=("s1", p_s1, slow + "&job=j-s1"))
        th1.start()
        t0 = time.time()
        while time.time() - t0 < 30 and not rm.making():
            time.sleep(0.05)
        making_pid = sorted(rm.making())
        maker = [m[0] for m in rm._members["engine"] if m[5] in making_pid]
        light = "/backtest?strategy=signal&spec=kept&res=1D&t0=1&t1=2"
        p_l = rm.take("engine", _work_key(light), "j-l")
        _ask("light", p_l, light + "&job=j-l")
        p_s2 = rm.take("engine", _work_key(slow), "j-s2")
        th2 = Thread(target=_ask, args=("s2", p_s2, slow + "&job=j-s2"))
        th2.start()
        th1.join(120)
        th2.join(120)
        made = (tmp / "made.txt").read_text().count("made") if (tmp / "made.txt").exists() else 0
        chk("...TWO REAL ENGINE CHILDREN: while one makes a rigged slow run under its turn, a light ask of the engine family answers within the standard and is not served by the "
            "making child; the asks for the run being made all go to it and get the one result, made once",
            maker == [p_s1] and p_l != p_s1 and got["light"][0]["pid"] not in making_pid and got["light"][1] < ASK_STANDARD_S and p_s2 == p_s1
            and got["s1"][0] == got["s2"][0] and got["s1"][0]["made"] == "SLOW" and made == 1,
            (maker, p_s1, p_l, p_s2, making_pid, got, made))
    finally:
        for m in rm._members["engine"]:
            if m[1] is not None:
                procs.kill_tree(procs.of(m[1].pid))


def _rig_two_makings(chk):
    """TWO MAKINGS HELD AT ONCE, AND THE ANSWERING PROCESS ANSWERS: the real pool and a real answering server in this process, two real engine
    children, two different rigged slow makings asked through the answering server one after the other, each holding its turn (the machine's
    record holds two) - while both are held /ping answers, a light ask answers within the standard and /progress says both counts; then the
    first ends, then the second. The silence is measured: the longest wait of a /ping sent every quarter second."""
    global _POOL
    import http.client
    import subprocess
    import scratch
    import paths as _pt
    tmp = Path(scratch.folder(prefix="orchard-two-makings-"))
    fileio.write_json(_pt.MAKING, {"peak": 1, "born": "seed"})          # the machine's memory holds two makings by construction
    ticks = {"slowA": 60, "slowB": 80}                                    # a quarter second each: the first is made in 15 s, the second in 20 s
    script = ("import sys, os, time, json; port = sys.argv[1]; sys.argv = [sys.argv[0], '--compute', port]; sys.path.insert(0, %r)\n"
              "import serve, strategy as S, derivations as D; from pathlib import Path\n"
              "TICKS = %r\n"
              "def make_of(spec):\n    def make():\n        open(%r, 'a').write('began ' + spec + '\\n')\n        for k in range(TICKS[spec]):\n"
              "            D.tick(k, TICKS[spec]); time.sleep(0.25)\n        return ([(spec, [{'t_end': 1}])], None, '1D')\n    return make\n"
              "def served(cfg):\n    if cfg['spec'] in TICKS:\n"
              "        return (cfg['spec'],), lambda: {'made': S._shared_run(('rig-two', cfg['spec']), Path(%r) / ('run_' + cfg['spec'] + '.json'), make_of(cfg['spec']))[0][0][0], 'pid': os.getpid()}\n"
              "    return ('kept', cfg['spec']), lambda: {'kept': cfg['spec'], 'pid': os.getpid()}\n"
              "S.served = served\nserve._serve_compute(int(port))\n") % (str(HERE), ticks, str(tmp / "began.txt"), str(tmp))

    def _spawn_rigged(family):
        s_ = socket.socket()
        s_.bind(("127.0.0.1", 0))
        cport = s_.getsockname()[1]
        s_.close()
        return cport, subprocess.Popen([sys.executable, "-c", script, str(cport)], env=dict(os.environ, ORCHARD_SUP_PID=procs.said(procs.me()), ORCHARD_FAMILY=family),
                                       cwd=str(HERE), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    was_pool = _POOL
    rm = _Pool(_spawn_rigged, 4)
    rm.start("engine")
    rm.start("engine")
    t0 = time.time()
    while time.time() - t0 < 60 and not all(m[2] for m in rm._members["engine"]):
        time.sleep(0.2)
    _POOL = rm
    front = _Server(("127.0.0.1", 0), partial(Handler, directory=str(HERE)))
    Thread(target=front.serve_forever, daemon=True).start()
    got = {}

    def _ask(name, path):
        t_ = time.perf_counter()
        c_ = http.client.HTTPConnection("127.0.0.1", front.server_address[1], timeout=120)
        c_.request("GET", path)
        r_ = c_.getresponse()
        body = r_.read()
        got[name] = (r_.status, json.loads(body) if body else None, time.perf_counter() - t_, time.perf_counter())
        c_.close()

    def _began():
        return [ln.split()[1] for ln in (tmp / "began.txt").read_text().splitlines()] if (tmp / "began.txt").exists() else []
    run = "/backtest?strategy=signal&spec=%s&res=1D&t0=1&t1=2&job=%s"
    th = {}
    try:
        th["A"] = Thread(target=_ask, args=("A", run % ("slowA", "j2-A")))
        th["A"].start()
        t0 = time.time()
        while time.time() - t0 < 30 and "slowA" not in _began():
            time.sleep(0.05)
        time.sleep(1.0)
        t_b = time.perf_counter()
        th["B"] = Thread(target=_ask, args=("B", run % ("slowB", "j2-B")))
        th["B"].start()
        pings, longest = [], 0.0
        while time.perf_counter() - t_b < 8.0:                             # a /ping a quarter second apart, both makings held (the first ends ~13 s after the second's ask)
            _ask("ping", "/ping")
            pings.append(got["ping"][2])
            longest = max(longest, got["ping"][2])
            time.sleep(0.25)
        both = sorted(set(_began()))
        _ask("light", run % ("kept", "j2-light"))
        _ask("progress", "/progress?jobs=j2-A,j2-B")
        prog = (got["progress"][1] or {}).get("jobs") or {}
        held = {k: (v or {}).get("total") for k, v in prog.items()}
        print("two makings held: the answering process's longest /ping %.1f s (of %d), the light ask %.1f s, progress %s" % (longest, len(pings), got["light"][2], held), flush=True)
        th["A"].join(120)
        th["B"].join(120)
        chk("TWO MAKINGS HELD AT ONCE, THE ANSWERING PROCESS ANSWERS: two different runs being made in two engine children, each under its turn, and while both are held "
            "every /ping answers within a second, a light ask of the engine family within the standard, and /progress says both counts; then the first is made, then the second",
            both == ["slowA", "slowB"] and longest < 1.0 and got["light"][0] == 200 and got["light"][2] < ASK_STANDARD_S and held == {"j2-A": 60, "j2-B": 80}
            and got["A"][1]["made"] == "slowA" and got["B"][1]["made"] == "slowB" and got["A"][3] < got["B"][3],
            (both, round(longest, 2), got.get("light"), held, got.get("A"), got.get("B")))
    finally:
        _POOL = was_pool
        front.shutdown()
        for m in rm._members["engine"]:
            if m[1] is not None:
                procs.kill_tree(procs.of(m[1].pid))


def _owned_ask_rig(chk):
    """THE ASK'S DOOR BY HAND (owned_ask, own_reply): a world where Broadcom's record AVGO@2018-01-02 carried AVGO through every day - so
    AVGO@2018-04-05, the id the old world gave it, is a name kept for it. Every parameter a handler reads as a security - ticker=, names=,
    benchmark=, a series' piece's ticker= - asked by the kept name and by the record's id reaches the handlers as one ask; an id nobody
    carried stays as written (the reader refuses it in words); a value at no security's place passes as sent whatever it holds (a saved
    strategy's, a mix's, a book's name; a line, read through the language's door; the page's kept names, answered by /own); an ask naming
    no id is itself and asks no world; /own answers the page's kept names, and with no world yet each as written."""
    from urllib.parse import parse_qs, urlsplit
    import dataset_query as dq
    import world as _w
    recs = [{"t": "AVGO@2018-01-02", "labels": [["AVGO", "2018-01-02", "2026-12-11"]]}, {"t": "MSFT@2018-01-02", "labels": [["MSFT", "2018-01-02", "2026-12-11"]]}]
    hand = {"recs": recs, "by_t": {m["t"]: m for m in recs}}
    loads, real = [], dq._load
    dq._load = lambda: (loads.append(1), hand)[1]
    try:
        asks = ["/candles?ticker={ID}&res=1D", "/members?names={ID},MSFT@2018-01-02", "/backtest?strategy=signal&benchmark={ID}&ticker=MSFT@2018-01-02",
                "/gains?series=" + "ticker%3D{ID}%26res%3D1D%3Bticker%3DMSFT%25402018-01-02%26res%3D1D", "/vocab?s=close&add=atr%3A14&chart={ID}"]
        seen = lambda a: (urlsplit(a).path, parse_qs(urlsplit(a).query, keep_blank_values=True))
        one = [seen(owned_ask(a.replace("{ID}", kept))) == seen(owned_ask(a.replace("{ID}", "AVGO@2018-01-02"))) for a in asks for kept in ("AVGO@2018-04-05", "AVGO%402018-04-05")]
        named = (seen(owned_ask(asks[0].replace("{ID}", "AVGO@2018-04-05")))[1]["ticker"], [parse_qs(p) for p in seen(owned_ask(asks[3].replace("{ID}", "AVGO@2018-04-05")))[1]["series"][0].split(";")])
        gone = owned_ask("/candles?ticker=GONE@2020-01-01&res=1D")
        as_sent = ["/saved?do=load&name=AVGO%402018-04-05%20dip", "/saved?do=load&name=AVGO@2018-04-05", "/mixes?do=load&name=AVGO@2018-04-05",
                   "/books?book=AVGO@2018-04-05", "/own?kept=AVGO@2018-04-05,AVGO@2018-04-05%20dip", "/indicators?ticker=AVGO@2018-01-02&spec=close%7EsAVGO%402018-04-05%2F1D",
                   "/vocab?s=close%7EsAVGO%402018-04-05%2F1D&add=atr%3A14%7EsAVGO%402018-04-05%2F1D&chart=AVGO@2018-01-02"]
        sent = [owned_ask(a) == a for a in as_sent]
        own = own_reply("/own?kept=AVGO@2018-04-05,AVGO@2018-04-05%20dip,AVGO,GONE@2020-01-01")["owned"]
        loads.clear()
        plain = (owned_ask("/candles?ticker=AVGO&res=1D"), owned_ask("/edge"), len(loads))
        def no_world():
            raise _w.NoWorldYet("the rig's machine has no world yet")
        dq._load = no_world
        bare = own_reply("/own?kept=AVGO@2018-04-05,AVGO")["owned"]
    finally:
        dq._load = real
    chk("THE ASK'S DOOR: an ask by a name kept for a security (ticker, names, benchmark, the chart's, a series' piece) is the ask by its record's id; an id nobody carried as written; a value at no security's place - a saved strategy's, a mix's, a book's name, the page's kept names, a line - passes as sent whatever it holds; an ask naming no id is itself, no world asked",
        all(one) and named == (["AVGO@2018-01-02"], [{"ticker": ["AVGO@2018-01-02"], "res": ["1D"]}, {"ticker": ["MSFT@2018-01-02"], "res": ["1D"]}]) and gone == "/candles?ticker=GONE@2020-01-01&res=1D"
        and all(sent) and plain == ("/candles?ticker=AVGO&res=1D", "/edge", 0), str((one, named, gone, sent, plain)))
    chk("THE PAGE'S MEMORY IS A READ (/own): each kept name at a security's place under its record's id - a kept id its record's, a name holding an id's form, a ticker and an id nobody carried as written; a machine with no world yet answers each as written",
        own == {"AVGO@2018-04-05": "AVGO@2018-01-02", "AVGO@2018-04-05 dip": "AVGO@2018-04-05 dip", "AVGO": "AVGO", "GONE@2020-01-01": "GONE@2020-01-01"}
        and bare == {"AVGO@2018-04-05": "AVGO@2018-04-05", "AVGO": "AVGO"}, str((own, bare)))


def _writes_selftest(chk):
    """A GET CHANGES NOTHING (2026-12-20), on a real server walking the real table (WRITES): each write's method swapped for a recorder,
    every route of the table asked by GET with the words of its write and then by POST - by GET no write is reached, a route with no read
    of its own answers 405, the server's own state (the jobs cancelled, the exit fuse, the leaving mark) as it was; by POST each route
    reaches its own method. The reads the same way, on their table (READS): each route reaches its own method, and a path that only
    begins with a route's name reaches none. The real cancel: a GET of it stops nothing, a POST stops the job and says the server's
    stamp. And the GET dispatch: READS names no write route that has no read, names every one the table says has, and no line of
    do_GET, _get, _get1 or a read's method calls a write's method."""
    import ast
    import http.client
    import derivations as _dv
    at = {}                                                     # a listener for each asker: a route is asked by the widest of those it answers
    for who in asker.ASKERS:
        at[who] = _Server(("127.0.0.1", 0), partial(Handler, directory=str(HERE)))
        at[who].listener = asker.Listener(who, who == asker.OWN)
        Thread(target=at[who].serve_forever, daemon=True).start()

    def ask(method, path):
        w_ = WRITES.get(path.split("?", 1)[0])
        port = at[min(w_.askers if w_ is not None else asker.THIS_COMPUTER, key=asker.ASKERS.index)].server_address[1]
        c = http.client.HTTPConnection("127.0.0.1", port, timeout=30)
        try:
            c.request(method, path, body=b"" if method == "POST" else None, headers={"Host": "127.0.0.1:%d" % port})
            r = c.getresponse()
            return r.status, r.getheader("Allow"), r.read()
        finally:
            c.close()
    words = "do=save&name=writes-rig&key=writes-rig&add=SPY&remove=SPY&cmd=remove&mix=writes-rig&capital=1&machine=writes-rig&browser=writes-rig&page=writes-rig&job=writes-rig-job"
    held = lambda: (sorted(_dv._CANCELLED), _hb["bye"], _LEAVING.is_set())
    real, made = dict(WRITES), []
    try:
        for r_, w_ in real.items():
            WRITES[r_] = w_._replace(make=lambda h, r_=r_: (made.append(r_), h._reply(b"{}", code=200)))
        before = held()
        by_get = {r_: ask("GET", "%s?%s" % (r_, words)) for r_ in real}
        reached_by_get, after = list(made), held()
        by_post = {r_: ask("POST", "%s?%s" % (r_, words))[0] for r_ in real}
        reached_by_post = made[len(reached_by_get):]
    finally:
        WRITES.clear()
        WRITES.update(real)
    unread = [r_ for r_, w_ in real.items() if not w_.read]
    chk("A GET CHANGES NOTHING: each of the %d routes of WRITES asked by GET with its write's words reaches no write, a route with no read of its own answers 405 (POST alone), and the server's state - the jobs cancelled, the exit fuse, the leaving mark - is as it was" % len(real),
        reached_by_get == [] and all(by_get[r_][0] == 405 and by_get[r_][1] == "POST" for r_ in unread) and after == before,
        ({r_: v_[0] for r_, v_ in by_get.items()}, reached_by_get, before, after))
    chk("...AND A POST REACHES EACH WRITE BY THE TABLE: every route of WRITES asked by POST reaches its own method, once",
        reached_by_post == list(real) and all(v_ == 200 for v_ in by_post.values()), (reached_by_post, by_post))
    reads, answered = dict(READS), []
    try:
        for r_ in reads:
            READS[r_] = reads[r_]._replace(make=lambda h, r_=r_: (answered.append(r_), h._reply(b"{}", code=200)))
        for r_ in reads:
            ask("GET", r_ + "?writes-rig=1")
        by_name, answered[:] = list(answered), []
        longer = {p_: ask("GET", p_)[0] for r_ in reads for p_ in (r_ + "x", r_ + "/x", r_ + "x?writes-rig=1") if p_ not in reads}
    finally:
        READS.clear()
        READS.update(reads)
    chk("A READ IS REACHED BY ITS WHOLE NAME: each of the %d routes of READS asked by GET reaches its own method, once; a path that only begins with a route's name (%d asked) reaches none and answers 404" % (len(reads), len(longer)),
        by_name == list(reads) and answered == [] and set(longer.values()) == {404}, (sorted(set(reads) ^ set(by_name)), answered[:8], {p_: c_ for p_, c_ in longer.items() if c_ != 404}))
    job = "writes-rig-%d" % os.getpid()
    st_g = ask("GET", "/cancel?job=" + job)[0]
    stopped_by_get = job in _dv._CANCELLED
    st_p, _a, body_p = ask("POST", "/cancel?job=" + job)
    stopped_by_post, stamp = job in _dv._CANCELLED, json.loads(body_p or b"{}").get("at")
    _dv._progdone(job)
    for srv in at.values():
        srv.shutdown()
        srv.server_close()
    chk("A CANCEL IS A POST: GET /cancel?job= answers 405 and stops nothing; POST /cancel?job= stops the job and says the moment it arrived (the server's own stamp)",
        st_g == 405 and not stopped_by_get and st_p == 200 and stopped_by_post and isinstance(stamp, float), (st_g, stopped_by_get, st_p, stopped_by_post, stamp))
    tree = ast.parse((HERE / "serve.py").read_text(encoding="utf-8"))
    handler = next(c for c in tree.body if isinstance(c, ast.ClassDef) and c.name == "Handler")
    fns = {f.name: f for f in handler.body if isinstance(f, ast.FunctionDef)}
    makers = {w_.make.__name__ for w_ in real.values()}
    called = sorted({n.attr for f in ["do_GET", "_get", "_get1"] + [m_.make.__name__ for m_ in READS.values()] for n in ast.walk(fns[f]) if isinstance(n, ast.Attribute) and n.attr in makers})
    chk("THE GET DISPATCH NAMES NO WRITE: READS answers no route of WRITES that has no read (none left to a GET), answers every one the table says is also read (or the sign-in is met first), and no line of do_GET, _get, _get1 or a read's method calls a write's method",
        not (set(READS) & set(unread)) and {r_ for r_, w_ in real.items() if w_.read} <= set(READS) | set(MET_FIRST) and not called,
        (sorted(set(READS) & set(unread)), sorted({r_ for r_, w_ in real.items() if w_.read} - set(READS) - set(MET_FIRST)), called))


def _read_by_books_selftest(chk):
    """A DEVICE CHANGES NOTHING A BOOK READS, on real servers over kept work of the rig's own (books.rig_read): every way to change a thing of a
    book's - a save, a delete, a rename onto it, away from it and onto itself - asked by a device and then by this computer."""
    import http.client
    from urllib.parse import urlencode
    import books as _B
    import lines as _lines
    import mix as _mix
    import saved_strategies as _ss
    servers = []

    def serve(listener):
        srv = _Server(("127.0.0.1", 0), partial(Handler, directory=str(HERE)))
        srv.listener = listener
        srv.daemon_threads = True
        Thread(target=srv.serve_forever, daemon=True).start()
        servers.append(srv)
        return srv.server_address[1]

    def ask(port, route, body=None, **words):
        c = http.client.HTTPConnection("127.0.0.1", port, timeout=30)
        try:
            c.request("POST", route + "?" + urlencode(words, doseq=True), body=json.dumps(body))
            r = c.getresponse()
            return r.status, json.loads(r.read() or b"{}").get("error")
        finally:
            c.close()
    with _B.rig_read() as (home, read):
        try:
            device, own = serve(asker.Listener(asker.SIGNED_IN, False)), serve(asker.PLAIN)
            files = lambda: [(home / n).read_bytes() for n in ("strategies.json", "lines.json", "mixes.json")]
            recipe, mix_, line = _ss.every()["loose"], _mix.every()["loose mix"], {"spec": "ret:{n}(close)", "words": "the rig's", "holes": [{"hole": "n", "words": "candles", "usual": 7}]}
            route = {"strategy": ("/saved", "name", recipe), "line": ("/lines", "key", line), "mix": ("/mixes", "name", mix_)}
            inside = [(x, do, r_, body, {w_: x[1]}) for x in read for r_, w_, body in [route[x[0]]] for do in ("save", "delete")]
            inside += [(("strategy", "traded"), "save", "/saved", recipe, {"name": "  traded "}), (("strategy", "traded"), "save", "/saved", recipe, {"name": ["traded", "loose"]}), (("mix", "traded mix"), "save", "/mixes", mix_, {"name": " traded mix"})]
            inside += [(("mix", a if a in ("traded mix", "not saved yet") else b), "rename", "/mixes", mix_, {"name": a, "from": b})
                       for a, b in (("traded mix", "traded mix"), ("traded mix", "loose mix"), ("not saved yet", "loose mix"), ("moved", "traded mix"))]
            before, wrong = files(), []
            for x, do, r_, body, words in inside:
                code, why = ask(device, r_, body, do=do, **words)
                if code != 400 or "only on the computer" not in (why or "") or not all("the book %r" % b in why for b in read[x]) or files() != before:   # the door's own words: a store's refusal says others
                    wrong.append((x, do, words, code, why, files() == before))
            chk("A DEVICE CHANGES NOTHING A BOOK READS: a strategy, a mix and a line a book trades by, each saved, deleted, renamed onto, away and onto itself, a name written with spaces or twice, and a name a book names before anything is saved under it "
                "(%d asks) - each refused in words that name the book, no store's file moved" % len(inside), not wrong, wrong[:6])
            outside = [ask(device, r_, body, do=do, **words) for r_, body, do, words in (
                ("/saved", recipe, "save", {"name": "the device's"}), ("/saved", recipe, "save", {"name": "the device's"}), ("/saved", None, "delete", {"name": "the device's"}), ("/saved", _ss.every()["traded"], "save", {"name": "a copy of the traded"}),
                ("/lines", line, "save", {"key": "rigs"}), ("/lines", dict(line, words="free"), "save", {"key": "free"}), ("/lines", None, "delete", {"key": "rigs"}),
                ("/mixes", mix_, "save", {"name": "the device's"}), ("/mixes", mix_, "rename", {"name": "moved", "from": "the device's"}), ("/mixes", mix_, "rename", {"name": "moved", "from": "moved"}), ("/mixes", None, "delete", {"name": "moved"}))]
            chk("...AND EVERYTHING ELSE IS ITS TO CHANGE: a strategy, a line and a mix no book reads, made, replaced, renamed and deleted, and a copy of a traded one under another name", all(got == (200, None) for got in outside), outside)
            said = [ask(own, "/saved", recipe, do="save", name="traded")[0], ask(own, "/lines", dict(line, words="deep"), do="save", key="deep")[0], ask(own, "/mixes", mix_, do="save", name="traded mix")[0],
                    ask(own, "/mixes", mix_, do="rename", name="traded mix", **{"from": "traded mix"})[0], ask(own, "/mixes", mix_, do="rename", name="not saved yet", **{"from": "loose mix"})[0]]
            kept = [_ss.every()["traded"]["spec"] == recipe["spec"], _lines.table()["deep"]["spec"] == line["spec"], _mix.every()["traded mix"] == mix_, "not saved yet" in _mix.every()]
            chk("THIS COMPUTER CHANGES WHAT IT CHANGED BEFORE: the same saves and renames asked here are made", said == [200] * 5 and all(kept), (said, kept))
        finally:
            for srv in servers:
                srv.shutdown()
                srv.server_close()


def _device_reads_selftest(chk):
    """What a device reads is what is held (_device_walk_selftest), walked in a process of its own that stands on a hand state - its data root, its saved work, the
    computer's home and the kept derivations in the rig's own folder, no setting of this machine's given: nothing this machine holds is read, nothing is kept
    beside it, and the walk is one wherever it runs."""
    import subprocess
    import scratch
    td = Path(scratch.folder(prefix="orchard-device-reads-"))
    stand = {k: v for k, v in os.environ.items() if k not in settings.TABLE and (not k.startswith("ORCHARD_") or k == "ORCHARD_PRIORITY")}
    stand.update(ORCHARD_LOCAL=str(td / "checkout" / ".local"), ORCHARD_DATA=str(td / "data"), ORCHARD_COMPUTER=str(td / "computer"), PYTHONIOENCODING="utf-8")
    walk = "import sys, json; sys.path[:0] = %r; import serve; serve._device_walk_selftest(lambda *said: print('SAID ' + json.dumps([said[0], bool(said[1]), str(said[2:])])))" % [str(HERE), str(HERE.parent / "library")]
    r = subprocess.run([sys.executable, "-c", walk], cwd=str(td), env=stand, capture_output=True, text=True, encoding="utf-8", timeout=600)
    told = [json.loads(ln[5:]) for ln in r.stdout.splitlines() if ln.startswith("SAID ")]
    for name, ok, note in told:
        chk(name, ok, note)
    chk("the device's walk went to its end", r.returncode == 0 and told, (r.returncode, r.stderr[-1500:]))


@contextlib.contextmanager
def _short_world_selftest(out):
    """A SERVER'S WORLD FOR A RIG (the process standing on a hand state): a name held short of what is read beside the benchmark (candles.rig_short), and the filings
    service and the refresh, stand-ins that write each ask of them in `out`. -> (the name, the asks of the archive and the feed, its three days' moments, the filings' folder)."""
    import candles as _c
    import edgar_fin
    import paths as _pt
    import scratch
    import sec
    import urllib.error
    import world as _wd
    sec_dir = Path(scratch.folder(prefix="orchard-filings-"))
    real = (sec.get, _pt.QUARTERS, _pt.EARN, refresh.main, globals()["_VERIFY"], edgar_fin.cik_for, refresh.served, globals()["_data_version"], globals()["_world_holds"])
    _pt.QUARTERS, _pt.EARN = sec_dir / "quarters", sec_dir / "earn"
    _pt.QUARTERS.mkdir()
    _pt.EARN.mkdir()
    _wd.location().mkdir(parents=True)                                # the folder of the world's cubes, as on a machine that has one

    def filings(*_a, **_k):
        out.append("the filings service")
        raise urllib.error.HTTPError("the rig's", 404, "no such filing", None, None)       # an answer: it has none of this name
    sec.get, edgar_fin.cik_for = filings, lambda t: 1
    refresh.main = lambda *a, **k: out.append("the refresh")
    refresh.served = lambda: {"state": "the rig's"}
    globals().update(_data_version=lambda: "the rig's", _world_holds=lambda res: None)   # the rig has the name's candles and no cube
    globals()["_VERIFY"] = False
    try:
        with _c.rig_short() as (nm, asks, days):
            yield nm, asks, days, sec_dir
    finally:
        sec.get, _pt.QUARTERS, _pt.EARN, refresh.main, globals()["_VERIFY"] = real[:5]
        edgar_fin.cik_for, refresh.served, globals()["_data_version"], globals()["_world_holds"] = real[5:]


def _device_walk_selftest(chk):
    """WHAT A DEVICE READS IS WHAT IS HELD, on real servers of this process over a name held short of what is read (candles.rig_short): every read a device
    may ask, walked as a device and then as this computer, with every way out of the machine and every place the world is built from watched - the archive's
    and the feed's asks, the filings service's, a connection to anywhere but this machine, the refresh, what is wanted of it, the store's files. The
    same watch on this computer's walk sees each of them move, so a count of none is a reading and not a blind eye."""
    import http.client
    import candles as _c
    import candle_store as _cs
    import paths as _pt
    import moment_rig
    import rules
    import world as _wd
    from urllib.parse import quote
    servers, out, watch = [], [], {"on": False}

    def heard(event, args):
        if watch["on"] and event == "socket.connect" and not str(args[1][0] if isinstance(args[1], tuple) else args[1]).startswith(("127.", "::1", "localhost")):
            out.append("a connection to another machine")
    sys.addaudithook(heard)

    def serve(listener):
        srv = _Server(("127.0.0.1", 0), partial(Handler, directory=str(HERE)))
        srv.listener = listener
        srv.daemon_threads = True
        Thread(target=srv.serve_forever, daemon=True).start()
        servers.append(srv)
        return srv.server_address[1]

    def ask(port, path, **headers):
        c = http.client.HTTPConnection("127.0.0.1", port, timeout=120)
        try:
            c.request("GET", path, headers=headers)
            r = c.getresponse()
            return r.status, r.headers, r.read()
        finally:
            c.close()

    def files(*folders):
        return {str(p): (p.stat().st_size, p.stat().st_mtime_ns) for f in folders for p in Path(f).rglob("*") if p.is_file()}
    real = dict(_wd.WANTS), dict(_cs.WANTED_FILES), dict(_hb)
    walks = {}
    try:
        device, own = serve(asker.Listener(asker.SIGNED_IN, False)), serve(asker.PLAIN)
        with _short_world_selftest(out) as (nm, asks, days, sec_dir):
            a, b = days[0] // 1_000_000, XT.now_ns() // 1_000_000
            series = "ticker=%s&res=%s&t0=%d&t1=%d" % (nm, _c.FINEST, a, b)
            held_day = "ticker=%s&res=%s&t0=%d&t1=%d&ind=earn" % (nm, _c.FINEST, a, days[1] // 1_000_000)    # one day, its candles held whole: what its chart lacks is the filings alone
            line = lambda what: [{"when": {"src": "close", "what": what, "obj": {"num": 1}}, "exec": "next_open"}]
            rule = {"buy": line("cross_up"), "sell": line("cross_down"), "universe": {"list": [nm]}, "slots": 1}
            words = {"A": a, "B": days[1] // 1_000_000, "T": b, "RES": _c.FINEST, "SID": nm, "FID": nm, "BENCH": nm, "SPEC": rules.encode(rule), "KEPT": nm, "GAINS": quote(series)}
            may = [r_ for r_, v_ in list(MET_FIRST.items()) + list(READS.items()) if asker.SIGNED_IN in v_.askers and r_ not in ("/life", "/")]
            paths_ = {r_: [x for x in moment_rig.RECIPES[r_][2] if "{WKEY}" not in x] for r_ in may if r_ in moment_rig.RECIPES}      # what each is asked for, in the page's own words (moment_rig.RECIPES)
            paths_ = {r_: [re.sub(r"\{(\w+)\}", lambda m: str(words[m[1]]), x) for x in xs] for r_, xs in paths_.items()}
            first = {"/candles": "/candles?" + series, "/indicators": "/indicators?" + series + "&ind=" + quote("earn,macro,rsi:5"), "/index.html": "/index.html?v=1", "/ping": "/ping"}
            paths_ = {r_: ([first[r_]] if r_ in first else []) + paths_.get(r_, []) for r_ in may}
            for who, port in (("a device", device), ("this computer", own)):
                del asks[:], out[:]
                _wd.WANTS.clear()
                _cs.WANTED_FILES.clear()
                _hb.update(last=0.0, seen=False, bye=7.0)
                recent, opens = len(_RECENT), files(_pt.STATE)
                held = files(_pt.ARCHIVE, _pt.DERIVED / "store", sec_dir)   # the archive's index beside them is read from it and kept by what it read: any reader's own derivation
                watch["on"] = True
                asked = {p_: ask(port, p_, **{"X-Page-Open": "1"}) for xs in paths_.values() for p_ in xs}
                got = {r_: asked[xs[0]] for r_, xs in paths_.items() if xs}
                got["the day held"] = ask(port, "/indicators?" + held_day)
                watch["on"] = False
                walks[who] = {"asks": sorted(set(asks + out)), "wants": (dict(_wd.WANTS), dict(_cs.WANTED_FILES)), "store": files(_pt.ARCHIVE, _pt.DERIVED / "store", sec_dir) != held, "heart": (_hb["last"] > 0, _hb["seen"], _hb["bye"]),
                              "ahead": (len(_RECENT) - recent, str(_opens_file()) in files(_pt.STATE) and files(_pt.STATE).get(str(_opens_file())) != opens.get(str(_opens_file()))), "got": got, "asked": asked}
    finally:
        watch["on"] = False
        _wd.WANTS.clear()
        _wd.WANTS.update(real[0])
        _cs.WANTED_FILES.clear()
        _cs.WANTED_FILES.update(real[1])
        _hb.clear()
        _hb.update(real[2])
        for srv in servers:
            srv.shutdown()
            srv.server_close()
    dev, mine = walks["a device"], walks["this computer"]
    said = lambda w, r_: w["got"][r_][2].decode("utf-8", "replace")
    chk("A DEVICE'S READS ASK NOTHING OUTSIDE AND WRITE NOTHING THE WORLD IS BUILT FROM: every read it may ask (%d) walked over a name held short - no ask of the archive, the feed or the filings service, no connection to another machine, "
        "no refresh started, nothing wanted of it, no file of the store written" % len(paths_), dev["asks"] == [] and dev["wants"] == ({}, {}) and not dev["store"], {k: dev[k] for k in ("asks", "wants", "store")})
    chk("...and the same walk as this computer asks each of them and writes the store: the watch sees what it is there to see", set(mine["asks"]) >= {"the archive", "the feed", "the filings service", "the refresh"} and mine["store"], (mine["asks"], mine["store"]))
    chk("A DEVICE IS SERVED WHAT IS HELD, AND TOLD WHAT IS NOT: its chart draws the candles held and says the rest; the filings never read are refused in words at their pane, and at the chart whose earnings need them",
        dev["got"]["/candles"][0] == 200 and len(json.loads(said(dev, "/candles"))["candles"]) > 0 and len(json.loads(said(dev, "/candles"))["unread"]) == 2 and json.loads(said(mine, "/candles"))["unread"] == []
        and all(dev["got"][r_][0] == 400 and json.loads(said(dev, r_))["error"].endswith(asking.NOT_YET) for r_ in ("/fin", "/fundamentals"))
        and dev["got"]["/indicators"][0] == 400 and json.loads(said(dev, "/indicators"))["error"].endswith(asking.NOT_YET)
        and dev["got"]["the day held"][0] == 200 and json.loads(said(dev, "the day held"))["meta"]["earn"]["error"].endswith(asking.NOT_YET) and len(json.loads(said(dev, "the day held"))["events"]["earn"]["earn"]) == 1,
        {r_: (dev["got"][r_][0], said(dev, r_)[-400:]) for r_ in ("/candles", "/fin", "/fundamentals", "/indicators", "the day held")})
    chk("THE HEARTBEAT AND THE EXIT FUSE ARE THIS COMPUTER'S PAGE'S: a device's walk moves neither; this computer's keeps the server up and puts the fuse out", dev["heart"] == (False, False, 7.0) and mine["heart"] == (True, True, None), (dev["heart"], mine["heart"]))
    chk("NOTHING IS MADE AHEAD FOR A DEVICE: its asks are not among those a new release answers before it takes the port, nor its page's open among those the machine makes", dev["ahead"] == (0, False) and mine["ahead"][0] > 0, (dev["ahead"], mine["ahead"]))
    yet = lambda v_: v_[0] == 400 and json.loads(v_[2])["error"].endswith(asking.NOT_YET)
    short = {who: {p_[:120]: (v_[0], v_[2][:200]) for p_, v_ in w["asked"].items() if v_[0] >= 400 and not (who == "a device" and yet(v_))} for who, w in walks.items()}
    chk("EVERY READ OF THE WALK REACHED ITS ASKING PLACE: each asked in the page's own words (%d asks of %d reads), every one answers this computer, and a device is answered or told the thing is not read yet - none died on the way"
        % (len(dev["asked"]), len(paths_)), short == {"a device": {}, "this computer": {}} and all(paths_.values()), (short, [r_ for r_, xs in paths_.items() if not xs]))
    here = lambda w: (w["got"]["/ping"][0], w["got"]["/ping"][1].get("X-Orchard"), w["got"]["/ping"][1].get("X-Orchard-Pid"), sorted({"alerts", "brokers"} & set(json.loads(said(w, "/datastatus")))))
    chk("WHICH FOLDER, WHICH PROCESS, THE OWNER'S ALERTS AND THE BROKER'S SETTINGS ARE TOLD TO THIS COMPUTER ALONE", here(dev) == (204, None, None, []) and here(mine)[1:] == (str(HERE), str(os.getpid()), ["alerts", "brokers"]), (here(dev), here(mine)))


def _hops_selftest(chk):
    """WHO ASKS, CARRIED ON EVERY HOP, on real servers of this process: a listener for each asker walks every route of the tables against its
    statement; a listener that reads no hop's words is sent every forged one; a hop with no word, a hop that asks for more, a compute child, a
    release of the page's own and one older than the word are met as they come. And the tree: no line of this file opens an ask of another
    process but the one hop, a life's stream and the process's own start."""
    import ast
    import http.client
    import books as _B
    global _POOL
    seen, servers = [], []

    def serve(listener, handler=None):
        srv = _Server(("127.0.0.1", 0), partial(handler or Handler, directory=str(HERE)))
        srv.listener = listener
        srv.daemon_threads = True
        Thread(target=srv.serve_forever, daemon=True).start()
        servers.append(srv)
        return srv.server_address[1]

    def ask(port, method, path, *words):
        c = http.client.HTTPConnection("127.0.0.1", port, timeout=30)
        try:
            c.putrequest(method, path)
            for k, v in words:
                c.putheader(k, v)
            if method == "POST":
                c.putheader("Content-Length", "0")
            c.endheaders()
            r = c.getresponse()
            return r.status, r.headers, r.read()
        finally:
            c.close()
    rec = lambda h: (seen.append((h.path.split("?", 1)[0], h.asker, h.headers.get(asker.HOP), _machine(h.headers))), h._reply(b"{}", code=200))
    tables, was_pool = [(t, dict(t)) for t in (MET_FIRST, READS, WRITES)], _POOL
    stated = {("GET", r_): v_.askers for r_, v_ in list(MET_FIRST.items()) + list(READS.items())}
    stated.update({("POST", r_): v_.askers for r_, v_ in WRITES.items()})
    told = {asker.OWN: serve(asker.PLAIN), asker.SIGNED_IN: serve(asker.Listener(asker.SIGNED_IN, False)), asker.STRANGER: serve(asker.Listener(asker.STRANGER, False))}
    sent = (asker.HOP, repr(time.time()))
    try:
        for t, real in tables:
            for r_, v_ in real.items():
                t[r_] = v_._replace(make=rec)
        _POOL = None
        wrong = []
        with _B.rig_read():                                     # the kept work a device's write is judged by: the rig's own
            for who, port in told.items():
                for (method, r_), askers in stated.items():
                    for words in ((), (sent, (asker.FOR, asker.OWN), (asker.MACHINE, "1"))):   # a request as it comes, and with every word of a hop forged
                        del seen[:]
                        code = ask(port, method, r_ + "?rig=1&name=hops-rig&key=hops-rig", *words)[0]
                        opens = {(asker.STRANGER, "/"), (asker.STRANGER, "/index.html"), (asker.SIGNED_IN, "/sign-in")}   # a page opened by one it is not for: sent on to the one that is
                        no = 303 if method == "GET" and (who, r_) in opens else 401 if who == asker.STRANGER else 403
                        want = (200, [(r_, who, sent[1] if words and who == asker.OWN else None, bool(words) and who == asker.OWN)]) if who in askers else (no, [])
                        if (code, seen) != want:
                            wrong.append((who, method, r_, bool(words), code, list(seen)))
        chk("EACH ROUTE ANSWERS WHO IT STATES: every route of the tables (%d) asked at a listener for each asker, as it comes and with every word of a hop forged - the method reached knows who asks, an asker not stated is refused "
            "before it (403; a stranger 401, a page opened sent to the sign-in); a listener for a device deletes a hop's words" % len(stated), not wrong, wrong[:6])
        alone = {r_ for (m_, r_), a_ in stated.items() if a_ == asker.THIS_COMPUTER}
        chk("THE ACCOUNT, THE BOOKS AND THE MACHINE ARE THIS COMPUTER'S ALONE, by their names", alone >= {"/portfolio", "/account/cmd", "/books", "/books/facts", "/books/new", "/books/cmd", "/landing", "/admin/relaunch", "/bye", "/asks", "/wants",
            "/proving", "/ring", "/ring/video", "/watchlist"} and {k_ for k_, a_ in stated.items() if asker.STRANGER in a_} == {("GET", "/sign-in"), ("POST", "/sign-in")}, sorted(alone))
        plain = told[asker.OWN]
        del seen[:]
        got = [ask(plain, "GET", "/saved", sent)[0], ask(plain, "GET", "/saved", sent, (asker.FOR, "admin"))[0], ask(plain, "GET", "/saved", sent, (asker.FOR, asker.OWN), (asker.FOR, asker.STRANGER))[0]]
        chk("A HOP WITHOUT ITS WORD IS SHUT, and one whose word is no asker; of two words the narrower speaks: none reaches a route (the narrower a stranger's: 401)", got == [403, 403, 401] and not seen, (got, seen))
        code, h_, body = ask(plain, "GET", "/saved", sent, (PAGE_HEADER, "a page's version"))
        chk("...A PAGE'S ASK WITHOUT THE WORD (passed on by a release older than it) IS TOLD TO RELOAD, and reaches no route", code == 409 and json.loads(body).get("reload") is True and not seen, (code, body[:120], seen))
        narrow = serve(asker.Listener(asker.SIGNED_IN, True))
        got = [(ask(narrow, "GET", r_, sent, (asker.FOR, asker.OWN))[0], ask(plain, "GET", r_, sent, (asker.FOR, asker.SIGNED_IN))[0]) for r_ in ("/portfolio", "/saved")]
        chk("A WORD NARROWS AND NEVER WIDENS: 'own' said to a listener for a device reads no account, 'signed-in' said to this computer's own reads none either; both read the saved list", got == [(403, 403), (200, 200)], got)
        echo = [ask(plain, "GET", "/saved", sent, (asker.FOR, w_))[1].get(asker.FOR) for w_ in asker.ASKERS] + [ask(plain, "GET", "/saved")[1].get(asker.FOR)]
        chk("THE ANSWER TO A HOP SAYS WHOM IT JUDGED, and a reply that is no hop's says nothing", echo == list(asker.ASKERS) + [None], echo)

        # THE FILES
        script = "/" + _page_files()[1].name
        files = {p_: [ask(told[w_], m_, p_)[0] for w_ in asker.ASKERS for m_ in ("GET", "HEAD")] for p_ in (script, "/serve.py", "/%73erve.py", "/./serve.py", "/../library/asker.py", "/index.html/", "/no-such-file")}
        READS["/"] = tables[1][1]["/"]
        files["/?x"] = [ask(told[w_], m_, "/?x")[0] for w_ in asker.ASKERS for m_ in ("GET", "HEAD")]
        READS["/"] = READS["/"]._replace(make=rec)
        chk("A FILE IS JUDGED AS THE FILE IT IS: a script of the page's is a device's too, the code and the page's own file without its version are this computer's alone, however the path is spelled, by GET and by HEAD; a stranger gets none, and opening the app is sent to the sign-in",
            files[script] == [200, 200, 200, 200, 401, 401] and all(v_[2:] == [403, 403, 303 if p_ == "/?x" else 401, 401] for p_, v_ in files.items() if p_ != script) and files["/serve.py"][:2] == [200, 200] and files["/?x"][:2] == [200, 200], files)

        # THROUGH A CHILD, AND ACROSS RELEASES
        class _Child(Handler):                                     # the child of the pool, in this process: it answers its family itself
            def _get1(self):
                rec(self)
        members = serve(asker.PLAIN, _Child)
        _POOL = _Pool(None, 1)
        _POOL.add("candles", members, ready=True)
        _POOL.add("engine", members, ready=True)
        through = []
        for who in (asker.OWN, asker.SIGNED_IN):
            del seen[:]
            code, h_, _b = ask(told[who], "GET", "/candles?ticker=A", (asker.MACHINE, "1"))
            through.append((code, [(x[0], x[1], x[2] is not None, x[3]) for x in seen], h_.get(asker.FOR)))
        chk("THROUGH A COMPUTE CHILD THE ASKER IS THE SAME: the child's method knows who asked at the door, and the machine's mark goes on from this computer alone",
            through == [(200, [("/candles", asker.OWN, True, True)], None), (200, [("/candles", asker.SIGNED_IN, True, False)], None)], through)
        del seen[:]
        book = _book_from_worker(plain, "rig", "a size")
        chk("A MAKING'S BOOK IS ASKED AS THE LEAST ASKER A BOOK IS READ TO, and is the machine's ask", book == {} and [(x[0], x[1], x[3]) for x in seen] == [("/book", asker.SIGNED_IN, True)], (book, seen))

        class _Older(http.server.BaseHTTPRequestHandler):           # a release older than the word: it answers whoever asks, and says for no one
            protocol_version = "HTTP/1.1"

            def answer(self):
                self.rfile.read(int(self.headers.get("Content-Length") or 0))
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream" if self.path.startswith("/life") else "application/json")
                self.send_header("Content-Length", "11")
                self.end_headers()
                self.wfile.write(b'{"older":1}')
            do_GET = do_POST = answer

            def log_message(self, *args):
                pass
        older = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Older)
        older.handle_error = lambda request, client_address: None      # a life it answered whole is let go mid-connection
        Thread(target=older.serve_forever, daemon=True).start()
        servers.append(older)
        peer = serve(asker.PLAIN)
        life = tables[0][1]["/life"]
        MET_FIRST["/life"] = life._replace(make=lambda h: (rec if h.server.server_address[1] == peer else life.make)(h))
        WRITES["/cancel"] = tables[2][1]["/cancel"]._replace(make=rec)
        real_release, real_foreign = globals()["_release_of"], Handler._foreign
        Handler._foreign = lambda h: None if h.server.server_address[1] == peer else h._asked_page()   # every page that names a version is another release's, but to that release
        across, heard_by = {}, {}
        try:
            for what, port in (("older", older.server_address[1]), ("this word's", peer)):
                globals()["_release_of"] = lambda page, port=port: port
                for who in (asker.OWN, asker.SIGNED_IN):
                    del seen[:]
                    got = [ask(told[who], "GET", "/saved", (PAGE_HEADER, "p")), ask(told[who], "POST", "/cancel?job=rig-across", (PAGE_HEADER, "p")), ask(told[who], "GET", "/life?%s=p" % PAGE_QUERY)]
                    across[(what, who)], heard_by[(what, who)] = [(g[0], b"reload" in g[2], b"older" in g[2]) for g in got], [(x[0], x[1]) for x in seen]
        finally:
            globals()["_release_of"], Handler._foreign = real_release, real_foreign
        reload_, older_ = (409, True, False), (200, False, True)
        chk("ACROSS RELEASES THE ASKER IS THE SAME: a read, a write and a life of a page another release serves reach that release's method as the asker at the door, and its replies come back",
            all(across[("this word's", w_)] == [(200, False, False)] * 3 and heard_by[("this word's", w_)] == [("/saved", w_), ("/cancel", w_), ("/life", w_)] for w_ in (asker.OWN, asker.SIGNED_IN)), (across, heard_by))
        chk("A RELEASE OLDER THAN THE WORD ANSWERS THIS COMPUTER AND NOBODY ELSE: a read, a write and a life passed on to it are relayed to this computer as ever; to a device each is the page's reload, never the older release's answer",
            across[("older", asker.OWN)] == [older_] * 3 and across[("older", asker.SIGNED_IN)] == [reload_] * 3, across)

        class _Silent(_Server):                                      # a server that states no listener
            listener = property(lambda srv: srv.__getattribute__("stated nowhere"))

            def handle_error(self, request, client_address):
                pass
        silent = _Silent(("127.0.0.1", 0), partial(Handler, directory=str(HERE)))
        Thread(target=silent.serve_forever, daemon=True).start()
        servers.append(silent)
        del seen[:]
        try:
            got = ask(silent.server_address[1], "GET", "/saved")[0]
        except (http.client.HTTPException, OSError) as ex:
            got = type(ex).__name__
        chk("A SERVER THAT STATES NO LISTENER ANSWERS NOTHING: the connection ends, no route is reached", isinstance(got, str) and not seen, (got, seen))
    finally:
        _POOL = was_pool
        for t, real in tables:
            t.clear()
            t.update(real)
        for srv in servers:
            srv.shutdown()
            srv.server_close()
    unsaid = []
    for make in (lambda: Read(Handler._read_saved), lambda: Write(Handler._write_saved, CURRENT, True), lambda: _stated({"/x": Read(Handler._read_saved, frozenset())}),
                 lambda: _stated({"/x": Write(Handler._write_saved, CURRENT, True, asker.A_DEVICE_TOO, None)}),
                 lambda: _stated({"/x": Read(Handler._read_saved, frozenset({asker.OWN, "admin"}))})):
        try:
            make()
            unsaid.append("made")
        except TypeError:
            unsaid.append("refused")
    chk("A ROUTE WITHOUT THE STATEMENT IS NO ENTRY: a read or a write that names no askers, names none, or names one that is no asker is refused where the table is made, and so is a write a device may ask that does not say which saved things it changes", unsaid == ["refused"] * 5, unsaid)
    tree = ast.parse(Path(__file__).read_text(encoding="utf-8"))
    opens = {}
    for f in [n for c in tree.body for n in (c.body if isinstance(c, ast.ClassDef) else [c]) if isinstance(n, ast.FunctionDef)]:
        if "chk" in [a.arg for a in f.args.args] or f.name.endswith("_selftest"):
            continue
        for n in ast.walk(f):
            if isinstance(n, ast.Call) and (getattr(n.func, "attr", None) or getattr(n.func, "id", None)) in ("urlopen", "create_connection", "HTTPConnection", "ask_landing"):
                opens.setdefault(f.name, 0)
                opens[f.name] += 1
    chk("EVERY ASK PASSED ON IS THE ONE HOP (_hop), read from this file's tree: beside it only a life's stream, which says the same words, and a process's own asks - a child's start, a launch's look, the landing's word to the children",
        opens == {"_hop": 1, "_relay_life": 1, "_until_ready": 1, "_adopt_running": 1, "_landing": 1}, opens)


def _events_waits():
    """WHAT AN EVENTS LIST NOT ASKED YET WAITS ON, in words: nothing in a world that stands still (None: it asks no source); else the machine's asker
    (refresh.py _events_feed) - on its way, or why it asks nothing: a setting a person has to give, or its rounds failing, each in its own words."""
    import events as _ev
    import rounds
    if XT.frozen():
        return None
    stopped = refresh.waits_on_person() or rounds.failing().get(refresh.EVENTS_ROUND)
    return "the machine cannot ask: " + stopped if stopped else _ev.FETCHING


def _events_served(waits, sources=None, clock=XT.now_ns):
    """THE FEED AS THIS INSTANCE KNOWS IT at its moment (clock(), ns): {at, ipos, divs, earnings} - each source's answer (events.answer)
    from what the machine held at that moment (events.held; THE EVENTS FEED IS THE MACHINE'S, 2026-10-31), `at` the newest moment anything
    of it was learned. A READ, on every instance: no source is asked here (the machine's one asker: refresh.py _events_feed), so nobody's
    pane waits for a vendor. waits: what a list not asked yet waits on (_events_waits)."""
    import events as _ev
    sources = sources or _ev.sources()
    now = clock()
    feed = _ev.held(now)
    return {"at": _ev.newest(feed), **{s: _ev.answer(sources[s], feed[s], now, waits) for s in _ev.SOURCES}}


def _events_at():
    """THE FEED'S OWN MOMENT as /datastatus carries it (events.newest of what is held at this instance's moment): the page that polls the status
    reads /events again when it has moved. None while nothing is held - and when the feed cannot be read, which its own pane says (/events),
    and the asker's failing round (the alert): the status of the data does not fall with it."""
    import events as _ev
    try:
        return _ev.newest(_ev.held(XT.now_ns()))
    except Exception:
        return None


def _events_route_rig(chk, vendor, calendar):
    """THE ROUTE READS: GET /events and /datastatus of a real server of a live clock on the feed's folder as its caller stands it (nothing held
    yet), every way to a source replaced by one that counts and refuses: nothing is asked and nothing written, whatever is held; what is not
    held is said to be on its way, or why it is not; once the machine's asker has looked, the rows are there and both routes say one moment."""
    import http.client
    import dataset_query as _dq
    import events as _ev
    import paths
    import rounds
    import scratch
    reached = []

    def never(url):
        reached.append(url)
        raise AssertionError("the route asked a source")
    was = (_ev.sources, refresh.waits_on_person, refresh.reach, refresh.served, globals()["_alerts"], paths.STATE, _dq.holder_of)
    _dq.holder_of = lambda t: t + "@rig"                    # who holds a symbol is the world's fact: a hand's here, no world is asked for
    paths.STATE = Path(scratch.folder(prefix="orchard-events-route-"))   # the rounds this rig says are its own machine's, never its starter's
    real = _ev.sources
    _ev.sources = lambda: real(never, never, lambda: ["AA"], pause=0)
    refresh.waits_on_person = lambda: None
    refresh.reach = refresh.served = lambda: {"state": "current"}
    globals()["_alerts"] = lambda: []
    srv = _Server(("127.0.0.1", 0), partial(Handler, directory=str(HERE)))
    Thread(target=srv.serve_forever, daemon=True).start()

    def got(path):
        c = http.client.HTTPConnection("127.0.0.1", srv.server_address[1], timeout=30)
        c.request("GET", path)
        d = json.loads(c.getresponse().read())
        c.close()
        return d
    try:
        a, a_status = got("/events"), got("/datastatus")
        chk("events: THE ROUTE READS AND NEVER ASKS: nothing held, a GET of /events in a live world asks no source and writes nothing; it answers the macro schedule at once and says of each source that the machine is fetching it, never a refusal",
            reached == [] and not _ev.feed_path().exists() and all(a.get(s) == {"waits": _ev.FETCHING} for s in _ev.SOURCES) and isinstance(a.get("macro"), list) and len(a["macro"]) > 0 and a["at"] is None and a_status.get("events_at", 0) is None, (reached, a, a_status))
        refresh.waits_on_person = lambda: "the rig's setting is not given"
        person = got("/events")
        refresh.waits_on_person = lambda: None
        rounds.said(refresh.EVENTS_ROUND, "OSError: the rig's disk is full")
        failing = got("/events")
        rounds.said(refresh.EVENTS_ROUND, None)
        chk("events: ...where the asker asks nothing the reason is said in its own words: a setting a person has to give, its failing round",
            person["ipos"] == {"waits": "the machine cannot ask: the rig's setting is not given"} and "the rig's disk is full" in failing["ipos"]["waits"] and got("/events")["ipos"] == {"waits": _ev.FETCHING}, (person, failing))
        now = XT.now_ns()
        _ev.ask_due(real(vendor, calendar, lambda: ["AA"], pause=0), [], lambda: now)
        files = {f: f.read_bytes() for f in _ev.feed_path().glob("*/*.json")}
        b, b_status = got("/events"), got("/datastatus")
        chk("events: ...after one look of the machine's asker the same GET gives every source's rows, complete, and /datastatus says the moment /events says; still nothing asked, no file touched",
            reached == [] and len(b["earnings"]["rows"]) > 0 and all("rows" in b[s] and "waits" not in b[s] and "error" not in b[s] for s in _ev.SOURCES) and b["at"] == now == b_status["events_at"]
            and files == {f: f.read_bytes() for f in _ev.feed_path().glob("*/*.json")}, (reached, b, b_status))
    finally:
        _ev.sources, refresh.waits_on_person, refresh.reach, refresh.served, globals()["_alerts"], paths.STATE, _dq.holder_of = was
        srv.shutdown(); srv.server_close()


def _events_rig(chk):
    """THE EVENTS FEED (2026-12-23), by fakes - no ask leaves the machine - through the server's one door and the machine's file, in a folder
    of the rig's own: a source's answer is its rows and what they lack; a date's list is asked again when its age reaches the distance
    left to it, the asks counted by the fake calendar itself; a refusal keeps every held list; a frozen world asks nothing."""
    import io
    import shutil
    import urllib.error
    import events as _ev
    import scratch as _scr_e
    import paths as _pt_e

    def refusing(url):
        raise urllib.error.HTTPError(url, 403, "Forbidden", {}, io.BytesIO(b""))
    vendor = lambda url: ({"results": [{"ticker": "ZZ V", "issuer_name": "Zed", "listing_date": "2026-12-23", "ipo_status": "Pending"}]} if "/ipos" in url
                          else {"results": [{"ex_dividend_date": "2026-12-24", "cash_amount": 0.5}]})
    rows_cal = lambda url: {"data": {"rows": [{"symbol": "BRK.B", "time": "time-pre-market"}]}}
    at = XT.inst(__import__("datetime").datetime(2026, 12, 22, 10, 0, tzinfo=XT.ET))   # a Tuesday morning, exchange time
    step = 24 * 3600 * XT.NS                                # one calendar label on, at the same hour
    was = _pt_e.CACHE_ROOT
    td = Path(_scr_e.folder(prefix="orchard-events-rig-"))
    asked = []                                             # the calendar's asks, counted by the fake

    def served(t, calendar=rows_cal, names=("AA",), vendor_get=vendor, frozen=False):   # the feed as answered at t: in a live world after one look of the machine's asker, in a frozen one as it is held
        del asked[:]
        srcs = _ev.sources(vendor_get, lambda url: (asked.append(url.split("date=")[1]), calendar(url))[1], lambda: list(names), pause=0)
        if not frozen:
            _ev.ask_due(srcs, [], lambda: t)
        return _events_served(None if frozen else _ev.FETCHING, srcs, clock=lambda: t)

    def fresh():
        shutil.rmtree(_ev.feed_path(), ignore_errors=True)

    def never(url):
        raise AssertionError("asked")
    lacks = lambda a_: {k: v for k, v in a_.items() if k != "rows"}
    try:
        _pt_e.CACHE_ROOT = td
        forbidden = "api.nasdaq.com answered HTTP 403 Forbidden (asked for the calendar of %s)"
        a = served(at, refusing)
        chk("events: a refusing source holding nothing answers its host and status alone, never an empty list, after one ask",
            a["earnings"] == {"error": forbidden % "2026-12-22"} and asked == ["2026-12-22"], (a["earnings"], asked))
        chk("events: ...beside it the sources that answered give their rows, complete",
            a["ipos"] == {"rows": [{"t": "ZZ", "name": "Zed", "date": "2026-12-23", "status": "pending", "lo": None, "hi": None}]} and a["divs"] == {"rows": [{"t": "AA", "date": "2026-12-24", "amt": 0.5, "pay": None}]}, (a["ipos"], a["divs"]))
        chk("events: ...under the same label nothing is asked again and the same is answered", served(at + step // 24, never, vendor_get=never) == a and asked == [], asked)
        chk("events: ...a frozen world at that moment answers the same", served(at + step // 24, never, vendor_get=never, frozen=True) == a and asked == [], asked)
        fresh()
        b = served(at, lambda url: {"data": {"rows": []}}, names=())
        chk("events: a source that answered nothing gives no rows, complete", b["earnings"] == {"rows": []} == b["divs"], b)
        fresh()
        c = served(at)["earnings"]
        chk("events: a source that answered gives its rows, one ask per weekday of the window", len(asked) == 33 and _ev.refusal(c) is None and c["rows"] == [{"t": "BRK-B", "date": x, "time": "bmo"} for x in asked], (len(asked), c))
        refused_at = served(at + step, refusing)
        kept_ = refused_at["earnings"]
        chk("events: A REFUSED REFRESH KEEPS THE HELD LISTS: one ask, every held date's rows shown, the dates due named as not refreshed since they were asked, the date never known as missing, and why",
            asked == ["2026-12-23"] and kept_["rows"] == c["rows"][1:]
            and lacks(kept_) == {"error": forbidden % "2026-12-23", "missing": ["2027-02-05"] if "2027-02-05" in kept_["missing"] else [], "stale": ["2026-12-23", "2026-12-24"], "since": at // 1_000_000}, (asked, lacks(kept_)))
        back = served(at + 2 * step, lambda url: {"data": {"rows": [{"symbol": "NEW"}]}})["earnings"]
        chk("events: ...the source answering again, the dates due are asked and theirs alone change",
            _ev.refusal(back) is None and [r for r in back["rows"] if r["t"] == "NEW"] == [{"t": "NEW", "date": x, "time": ""} for x in asked] and 0 < len(asked) <= 7 and any(r["t"] == "BRK-B" for r in back["rows"]), (asked, back))
        turned = served(at + step - 1, never, vendor_get=never, frozen=True)["earnings"]
        chk("events: A FROZEN WORLD BETWEEN TWO ASKS OF ONE LIST ANSWERS THE EARLIER ONE'S ROWS: under the first label as served then, complete; once the label has turned and before the next ask, the same rows and what is due named; nothing is asked",
            served(at + step // 2, never, vendor_get=never, frozen=True)["earnings"] == c and turned == {**kept_, "error": _ev.UNASKED} and asked == [], (turned, asked))
        mid = served(at + 2 * step - 1, never, vendor_get=never, frozen=True)
        chk("events: ...and after the refusal, before the later answers: the held rows, what they lack and the source's own reason, as served then; nothing is asked",
            served(at + step, never, vendor_get=never, frozen=True) == refused_at and mid["at"] == at + step and {r["t"] for r in mid["earnings"]["rows"]} == {"BRK-B"} and mid["earnings"]["error"] == kept_["error"] and asked == [], (mid["at"], lacks(mid["earnings"])))
        fresh()

        def second_refused(url):
            if len(asked) == 2:
                raise ConnectionResetError("reset by peer")
            return rows_cal(url)
        d = served(at, second_refused)["earnings"]
        chk("events: a part refused with none held: the rows of the parts that answered, the others named as not known, and why; no later part is asked",
            asked == ["2026-12-22", "2026-12-23"] and d["rows"] == c["rows"][:1] and lacks(d) == {"error": "ConnectionResetError: reset by peer (asked for the calendar of 2026-12-23)", "missing": d["missing"], "stale": [], "since": None} and len(d["missing"]) == 32 and d["missing"][0] == "2026-12-23", (d, asked))
        fresh()

        def nokey(url):
            raise RuntimeError("POLYGON_API_KEY is not given")
        e = served(at, lambda url: {"data": {"rows": []}}, vendor_get=nokey)
        chk("events: the vendor's failure refuses each of its sources in its words; the calendar's empty answer stands",
            e["ipos"] == {"error": "RuntimeError: POLYGON_API_KEY is not given (asked for the IPO calendar: listed, page 1)"} and e["divs"] == {"error": "RuntimeError: POLYGON_API_KEY is not given (asked for the dividends of AA)"} and e["earnings"] == {"rows": []}, e)
        fresh()

        def paged(url):                                    # the listed calendar in two pages, the second refused; the pipeline in one
            if "cursor" in url:
                raise ConnectionResetError("reset by peer")
            return {"results": [{"ticker": "P1", "listing_date": "2026-12-23"}], "next_url": "https://x/ipos?cursor=2"} if "listing_date.gte" in url else {"results": []}
        p = served(at, names=(), vendor_get=paged)["ipos"]
        chk("events: a page refused: the page before it stands, the page not known is named", [r["t"] for r in p["rows"]] == ["P1"] and p["missing"] == ["listed, page 2", "pending, page 1", "rumored, page 1"] and "listed, page 2" in p["error"], p)
        fresh()
        two = lambda url: ({"results": [{"ticker": "BIG", "total_offer_size": 9}, {"ticker": "SMALL", "total_offer_size": 1}, {"ticker": "HUGE", "total_offer_size": 99}, {"ticker": "DATED", "listing_date": "2027-01-05"}]} if "pending" in url
                           else {"results": [{"ticker": "L2", "listing_date": "2026-12-24"}]} if "cursor" in url
                           else {"results": [{"ticker": "L1", "listing_date": "2026-12-23"}, {"ticker": "BIG", "listing_date": "2026-12-23"}], "next_url": "https://x/ipos?cursor=2"} if "listing_date.gte" in url else {"results": []})
        q = served(at, names=(), vendor_get=two)["ipos"]["rows"]
        chk("events: the listed pages in their order, then the undated offers, the biggest first, each name once, its size not sent",
            [r["t"] for r in q] == ["L1", "BIG", "L2", "HUGE", "SMALL"] and not any("size" in r for r in q), q)
        fresh()
        earnings = _ev.sources(vendor, lambda url: (asked.append(url), rows_cal(url))[1], lambda: [], pause=0)["earnings"]

        def simulated(start, every):                       # THE CALENDAR ASKED FOR 200 LABELS RUNNING from nothing held: its asks at each label opened, counted by the fake; whatever broke the rule
            k_, counts, broke = _ev.nothing(), [], []
            for n in range(0, 200, every):
                t = start + n * step
                for again in (False, True):                # opened twice under each label
                    del asked[:]
                    _ev.refresh(earnings, k_, t, lambda: t, lambda ask: None)
                    if again:
                        broke += asked
                    else:
                        counts.append(len(asked))
                        broke += [x for x in set(asked) if asked.count(x) > 1]
                broke += [n] if _ev.refusal(_ev.answer(earnings, k_, t)) else []
            return counts, broke
        first, *then = simulated(at - step, 1)[0]
        chk("events: A KEPT LIST MAY BE AS OLD AS ITS DATE IS FAR, 200 labels running from a Monday: the calendar's asks, counted by the fake: first %d (33), then most %d (7), least %d (2), mean %.2f (under 5)" % (first, max(then), min(then), sum(then) / len(then)),
            first == 33 and max(then) <= 7 and min(then) == 2 and sum(then) / len(then) < 5, then)
        runs = {w: simulated(at + (w - 1) * step, 1) for w in range(7)}
        chk("events: ...from each weekday: no date asked twice under one label, none left older than its distance; most asks after the first fill %s, all within 9; once the first fill's window has gone by %s, all within 6" % ([max(c_[1:]) for c_, _b in runs.values()], [max(c_[46:]) for c_, _b in runs.values()]),
            all(not broke and c_[0] <= 33 and max(c_[1:]) <= 9 and max(c_[46:]) <= 6 and sum(c_[1:]) / len(c_[1:]) < 5 for c_, broke in runs.values()), runs)
        first, *then = simulated(at - step, 2)[0]
        chk("events: ...opened every second label from a Monday: first %d, then most %d (11), mean %.2f (under 8)" % (first, max(then), sum(then) / len(then)), first == 33 and max(then) <= 11 and sum(then) / len(then) < 8, then)
        both = []
        src = _ev.sources(vendor, lambda url: (both.append(url), time.sleep(0.002), rows_cal(url))[2], lambda: [], pause=0)
        ts = [Thread(target=lambda: _ev.ask_due(src, [], lambda: at)) for _ in range(3)]
        for t in ts:
            t.start()
        for t in ts:
            t.join()
        chk("events: three askers at once on nothing held ask each date once", len(both) == 33, len(both))
        fresh()
        _events_route_rig(chk, vendor, rows_cal)
        fresh()
        gone = served(at, never, vendor_get=never, frozen=True)
        chk("events: a frozen world holding no lists says so at every source, never nothing scheduled",
            all(gone[s] == {"error": _ev.UNASKED} for s in _ev.SOURCES) and gone["at"] is None, gone)
    finally:
        _pt_e.CACHE_ROOT = was
        shutil.rmtree(td, ignore_errors=True)


def _drops_rig(chk):
    """A WATCH IS ONE ASK'S: on a _Drops of its own and real connections. The page's connection here answers the look of _Drops' thread by doing
    first what the asks' own thread does meanwhile - ask A ends, the next request is read and ask B's watch begins - so an older look is acted
    on every time, by construction."""
    import queue
    sent = queue.Queue()
    drops = _Drops()
    drops._cancel = lambda w: sent.put((w.port, w.job))

    def cancelled():
        try:
            return sent.get(timeout=10)                   # the bound of a cancel that never comes
        except queue.Empty:
            return None

    class _Kept:
        def __init__(self, sock):
            self.sock, self.a, self.looked = sock, None, threading.Event()

        def fileno(self):
            return self.sock.fileno()

        def recv(self, n, flags=0):
            got = self.sock.recv(n, flags)
            if not self.looked.is_set():
                drops.forget(self.a)
                self.sock.recv(4096)
                drops.watch(self, 2, "ask-B", asker.OWN)
                self.looked.set()
            return got
    here, page = socket.socketpair()
    here2, page2 = socket.socketpair()
    try:
        kept = _Kept(here)
        kept.a = drops.watch(kept, 1, "ask-A", asker.OWN)
        page.sendall(b"GET /b HTTP/1.1\r\n\r\n")
        looked = kept.looked.wait(10)
        page.close()
        got = cancelled()
        chk("A WATCH IS ONE ASK'S (2026-12-24: the next ask on a kept connection came within one look at it, lost its watch to the ask before it, and worked 7.2 s for a page that had "
            "dropped it): ask A's connection is looked at while A ends and ask B begins on it; the page then drops B, and B's job is cancelled at B's port, A's never",
            looked and got == (2, "ask-B") and sent.empty(), (looked, got))
        a = drops.watch(here2, 1, "ask-A", asker.OWN)
        drops.watch(here2, 2, "ask-B", asker.OWN)
        drops.forget(a)
        page2.close()
        got = cancelled()
        chk("...and the end of ask A, however late, ends A's watch alone: B, dropped, is cancelled at its own port", got == (2, "ask-B") and sent.empty(), got)
    finally:
        for s_ in (here, page, here2, page2):
            s_.close()


def _selftest():
    """KEPT CONNECTIONS (2026-10-02): every kind of reply the server gives arrives whole on ONE kept connection - a json reply, the
    heartbeat's bodiless 204, the redirect, a POST with a body (read before its reply), a POST's 404, a static file - and the server
    accepted exactly one connection for them (a reply without its length would leave the next request hanging; an unread body would
    be taken for the next request). A missing file's error reply closes its connection; the next request is answered on a new one."""
    import http.client
    ok = True

    def chk(name, cond, note=""):
        nonlocal ok
        ok = ok and bool(cond)
        print(("PASS " if cond else "FAIL "), name, note)

    import paths as _pt_c
    _name_release("5e" * 20)                # a hand commit: which one it is decides nothing here
    _pt_c.stand_rig("orchard-serve-rig-")   # A RIG IS A PROOF ON HAND-MADE THINGS: its asks' record, its makings and the engine children it starts stand on hand things of its own
    _rig_stretch(chk)
    _asked_rig(chk)
    _one_door_selftest(chk)
    _start_apart_selftest(chk)
    _writes_selftest(chk)
    _hops_selftest(chk)
    _device_reads_selftest(chk)
    _read_by_books_selftest(chk)
    _owned_ask_rig(chk)
    _drops_rig(chk)
    _events_rig(chk)
    import fileio as _fio_f
    import kept as _kp_f
    import world as _w_f
    lk_f = _failure(_fio_f.Held("the lock x was not released in 60 s"))
    moment_f = [_failure(e_).get("transient") for e_ in (_fio_f.Refused("replacing x: another process held it past two seconds"), _w_f.NoWorldYet("no world on this machine yet"), Passing("compute child unreachable: x"))]
    chk("AN ASK'S ERROR SAYS WHETHER IT WAS BORN OF THE MOMENT: a lock held past its wait, a file another process held past its wait, no world yet and the server's own passing replies are said whole and transient (the page asks them again); a refusal in the code's words, a read no identity covers and a failure of the code are said whole with no transient - the answer to their ask, which the page never asks again by itself",
        lk_f == {"error": "Held: the lock x was not released in 60 s", "transient": True} and _failure(ValueError("no such rule")) == {"error": "no such rule"}
        and _failure(_kp_f.Unkept("k read what no identity of its stage covers: [...]")) == {"error": "Unkept: k read what no identity of its stage covers: [...]"} and _failure(KeyError("x")) == {"error": "KeyError: 'x'"}
        and moment_f == [True, True, True] and _failure(Passing("compute child unreachable: x"))["error"] == "compute child unreachable: x" and _failure(PermissionError("x")) == {"error": "PermissionError: x"}, (lk_f, moment_f))
    import settings as _st_f
    person_f = [_failure(e_) for e_ in (_st_f.Missing("the setting X is not given: put X=... in f"), _st_f.Bad("the setting X in f cannot be read: why"), Passing("w", waits_on_person=True))]
    chk("AN ASK'S ERROR SAYS WHO MENDS IT, AS IT WAS BORN: a setting Missing or Bad is said person, in its own words, and stands (not of the moment); a reply of the moment that carries such a cause is person and transient; any other error carries no person",
        person_f == [{"error": "the setting X is not given: put X=... in f", "person": True}, {"error": "the setting X in f cannot be read: why", "person": True}, {"error": "w", "transient": True, "person": True}]
        and "person" not in lk_f and "person" not in _failure(KeyError("x")) and "person" not in _failure(Passing("x")), person_f)

    class _Counted(_Server):
        accepted = 0

        def get_request(self):
            self.accepted += 1
            return super().get_request()

    srv = _Counted(("127.0.0.1", 0), partial(Handler, directory=str(HERE)))
    Thread(target=srv.serve_forever, daemon=True).start()
    c = http.client.HTTPConnection("127.0.0.1", srv.server_address[1], timeout=10)
    got = []
    for method, path, body in (("GET", "/subsectors.json", None), ("GET", "/ping", None), ("GET", "/", None), ("POST", "/bye", b"x" * 64), ("POST", "/saved?do=list", None), ("POST", "/saved?do=x", None),
                               ("POST", "/nosuch", None), ("GET", "/selftest.js", None), ("GET", "/ping", None)):
        c.request(method, path, body=body)
        r = c.getresponse()
        n = len(r.read())
        got.append((method, path, r.status, r.version, n))
    one = srv.accepted
    chk("nine replies of every kind on ONE kept connection - json, the bodiless 204, the redirect, a POST with a body, two refused POSTs (json, nothing written), a POST's 404, a static file, a 204 again - each whole, HTTP/1.1, one connection accepted",
        [g[2] for g in got] == [200, 204, 302, 204, 400, 400, 404, 200, 204] and all(g[3] == 11 for g in got) and got[0][4] > 0 and got[4][4] > 0 and got[7][4] > 0 and one == 1, str((got, one)))
    c.request("GET", "/nosuchfile.js")
    r = c.getresponse(); r.read(); miss = r.status
    import world as _wd_rig
    was_wants = dict(_wd_rig.WANTS)
    _wd_rig.WANTS.clear()
    _wd_rig.want("a size")
    import candle_store as _cs_rig
    was_files = dict(_cs_rig.WANTED_FILES)
    _cs_rig.WANTED_FILES.clear()
    _cs_rig.want_file("a size", "a name")
    c.request("GET", "/wants")
    r = c.getresponse(); said_w = json.loads(r.read())
    _wd_rig.WANTS.clear()
    _wd_rig.WANTS.update(was_wants)
    _cs_rig.WANTED_FILES.clear()
    _cs_rig.WANTED_FILES.update(was_files)
    chk("/wants answers what this program's reads asked for: the cubes with who asked, the files", said_w["cubes"].get("a size", {}).get("pid") == os.getpid() and said_w["files"] == [["a size", "a name"]], said_w)
    c.request("GET", "/ping")
    r = c.getresponse(); r.read(); after = r.status
    chk("a missing file's error reply closes its connection; the next request is answered on a new one", miss == 404 and after == 204 and srv.accepted == 2, str((miss, after, srv.accepted)))
    c.close()
    # THE INSTANCE'S NOW IS SAID WITH THE EDGE (/edge: the page's one source of what moment it is): pinned (exchange_time._PINNED, as the rigs
    # pin it) at 2025-12-13 00:00 New York, /edge says that moment and that it stands still, its edge the last moment traded by then; unpinned,
    # the wall clock's now, running
    import exchange_time as _XTe
    import time as _tme
    def _edge():
        ce = http.client.HTTPConnection("127.0.0.1", srv.server_address[1], timeout=30)
        try:
            ce.request("GET", "/edge?eth=0")
            return json.loads(ce.getresponse().read())
        finally:
            ce.close()
    pin_was, at_e = _XTe._PINNED, _XTe.et("2025-12-13", "00:00") // 1_000_000
    try:
        _XTe._PINNED = str(at_e)
        still = _edge()
        _XTe._PINNED = None
        running = _edge()
    finally:
        _XTe._PINNED = pin_was
    chk("THE INSTANCE'S NOW IS SAID WITH THE EDGE: pinned at 2025-12-13 00:00 New York, /edge says that moment and that it stands still, its edge Friday's close; unpinned, the wall clock's now, running",
        still.get("now") == at_e and still.get("frozen") is True and _XTe.wall(still["t"] * 1_000_000) == "2025-12-12 16:00"
        and running.get("frozen") is False and abs(running.get("now", 0) - _tme.time() * 1000) < 60_000, str((still, running)))
    srv.shutdown(); srv.server_close()
    # A FAILURE OF THE SERVER'S OWN WORK IS NEVER SILENT: an endpoint whose outbound call drops (a ConnectionError that is not the
    # browser leaving) is answered 500 naming it, its traceback in the log, and the kept connection still serves the next request
    import io

    class _Rigged(Handler):
        def _get(self):
            if self.path.startswith("/rig-outbound"):
                raise ConnectionResetError("the server's own call dropped")
            return super()._get()
    srv2 = _Counted(("127.0.0.1", 0), partial(_Rigged, directory=str(HERE)))
    Thread(target=srv2.serve_forever, daemon=True).start()
    c2 = http.client.HTTPConnection("127.0.0.1", srv2.server_address[1], timeout=10)
    err_was, cap = sys.stderr, io.StringIO()
    sys.stderr = cap
    try:
        c2.request("GET", "/rig-outbound")
        r = c2.getresponse(); body = r.read().decode("utf-8", "replace"); code = r.status
        c2.request("GET", "/ping")
        r = c2.getresponse(); r.read(); after = r.status
    finally:
        sys.stderr = err_was
    chk("an outbound connection error is the server's failure, not the browser leaving: answered 500 naming it, its traceback logged, the connection still serves",
        code == 500 and "ConnectionResetError" in body and "own call dropped" in body and "Traceback" in cap.getvalue() and after == 204 and srv2.accepted == 1,
        str((code, body[:120], after, srv2.accepted, cap.getvalue()[-160:])))
    c2.close(); srv2.shutdown(); srv2.server_close()
    # A REQUEST'S TIME BEGINS AT ITS ARRIVAL: on a kept connection idle 1.5 s between two pings, the second's wire line says its own time
    # (a ping's few milliseconds) and the idle wait before it apart - never the wait as the request's time
    was_v4 = globals()["_VERIFY"]
    globals()["_VERIFY"] = True
    srv4 = _Counted(("127.0.0.1", 0), partial(Handler, directory=str(HERE)))
    Thread(target=srv4.serve_forever, daemon=True).start()
    c4 = http.client.HTTPConnection("127.0.0.1", srv4.server_address[1], timeout=10)
    sys.stderr = cap4 = io.StringIO()
    try:
        c4.request("GET", "/ping")
        r = c4.getresponse(); r.read()
        time.sleep(1.5)
        c4.request("GET", "/ping")
        r = c4.getresponse(); r.read()
        t_w = time.time()
        while "#2 GET /ping" not in cap4.getvalue() and time.time() - t_w < 10:
            time.sleep(0.01)                    # the server writes a request's line once it has answered, on its own thread: read once written (the rig had given the output back first, and found none)
    finally:
        sys.stderr = err_was
        globals()["_VERIFY"] = was_v4
    c4.close(); srv4.shutdown(); srv4.server_close()
    second = [ln for ln in cap4.getvalue().splitlines() if "#2 GET /ping" in ln]
    m4 = re.search(r"-> 204 \d+B (\d+)ms after ([\d.]+) s idle", second[0]) if second else None
    chk("A REQUEST'S TIME BEGINS AT ITS ARRIVAL: on a kept connection idle 1.5 s, the next request's wire line says its own time and the idle wait before it apart",
        m4 is not None and int(m4.group(1)) < 500 and float(m4.group(2)) >= 1.4 and srv4.accepted == 1, (second, srv4.accepted))
    # AN ASK'S LINE IS ONE LINE: an ask past the standard says OVER at its own line's end, and the line after it begins as a line does
    class _SlowAsk(Handler):
        def _get(self):
            if self.path.startswith("/rig-slow"):
                time.sleep(ASK_STANDARD_S + 0.2)
                self._reply(b"{}", code=200)
                return
            return super()._get()
    srv5 = _Counted(("127.0.0.1", 0), partial(_SlowAsk, directory=str(HERE)))
    Thread(target=srv5.serve_forever, daemon=True).start()
    c5 = http.client.HTTPConnection("127.0.0.1", srv5.server_address[1], timeout=10)
    sys.stderr = cap5 = io.StringIO()
    try:
        for path5 in ("/rig-slow", "/ping"):
            c5.request("GET", path5, headers={"X-Orchard-Machine": "1"})   # the machine's ask: no line of the user's record
            r = c5.getresponse(); r.read()
        time.sleep(0.2)
        sys.stderr.write("the line after\n")
    finally:
        sys.stderr = err_was
    c5.close(); srv5.shutdown(); srv5.server_close()
    lines5 = cap5.getvalue().splitlines()
    slow5 = [ln for ln in lines5 if "[ask]" in ln and "/rig-slow" in ln]
    chk("AN ASK'S LINE IS ONE LINE: an ask past the standard ends its own line with OVER, and no line begins with it",
        len(slow5) == 1 and slow5[0].endswith(" OVER %.0f s" % ASK_STANDARD_S) and not any(ln.startswith(" OVER") for ln in lines5) and "the line after" in lines5, lines5[-4:])
    # the browser leaving is named at its own connection - _ClientGone - and only that is swallowed
    class _Broken:
        closed = False

        def write(self, b):
            raise ConnectionAbortedError(10053, "aborted")
    try:
        _ClientIO(_Broken()).write(b"x"); named = False
    except _ClientGone:
        named = True
    caught = []
    srv3 = _Server(("127.0.0.1", 0), partial(Handler, directory=str(HERE)))
    sys.stderr = cap3 = io.StringIO()
    try:
        for exc in (_ClientGone("gone"), ConnectionResetError("outbound")):
            try:
                raise exc
            except Exception:
                srv3.handle_error(None, ("127.0.0.1", 0))
    finally:
        sys.stderr = err_was
    srv3.server_close()
    chk("the browser's connection failing is _ClientGone and swallowed silently; any other connection error reaching the server is printed",
        named and "outbound" in cap3.getvalue() and "gone" not in cap3.getvalue(), str((named, cap3.getvalue()[-200:])))
    fam = {"/derive?name=beta": "clustering", "/ranking?set=sp500": "clustering", "/setups?x=1": "clustering",
           "/gderive?name=dollarvol&kind=sector": "clustering", "/gderive?name=dollarvol&kind=tree": "world", "/world?set=world": "world",
           "/wderive?x=1": "world", "/lineages?x=1": "world", "/backtest?x=1": "engine", "/book?x=1": "engine", "/candles?ticker=A": "candles",
           "/gains?series=a": "candles", "/indicators?ind=sma": "candles", "/profile?src=vol": "candles"}
    took = {p: [n for n, t in CHILDREN if t(p)] for p in list(fam) + ["/status", "/progress?jobs=a", "/cancel?job=a", "/index.html", "/events", "/datastatus",
                                                                     "/books", "/books/facts", "/books/new?mix=x&capital=1&mode=sim", "/books/cmd?name=a&cmd=pause"]}   # A ROUTE IS A NAME (2026-11-03): the Books pane's asks are the worker's, not /book's
    chk("THE COMPUTE CHILDREN, ONE TABLE: each family's ask is a route of READS and goes to exactly its child - the candle family's to its own; the page, its ticks, progress and cancel stay with the worker; "
        "A ROUTE IS A NAME: /books, /books/new and /books/cmd are the worker's, not the engine's /book",
        {p.split("?", 1)[0] for p in fam} <= set(READS) and all(took[p] == [n] for p, n in fam.items()) and all(took[p] == [] for p in took if p not in fam), str(took))
    # THE BROKER'S WORD AS LAST READ (2026-11-06): a broker whose view takes 1.5 s - the pane's ask is answered at once, before the first word with
    # the moment its read began, then with the last word; one read under way at a time; a failed read is said as the word
    class _SlowIbkr:
        reads = 0

        def view(self):
            _SlowIbkr.reads += 1
            time.sleep(1.5)
            if _SlowIbkr.reads == 3:
                raise RuntimeError("the gateway said no")
            return {"at": "read %d" % _SlowIbkr.reads, "orders": [], "fills": [], "positions": {}, "values": {}}
    was_v = globals()["_VERIFY"]
    globals()["_VERIFY"] = False
    _BROKER_READERS[("ibkr-paper", "rig-slow")] = _SlowIbkr()
    try:
        ask = lambda: (lambda t0: (_broker_view("ibkr-paper", book="rig-slow"), time.perf_counter() - t0))(time.perf_counter())
        w1, s1 = ask()
        w2, s2 = ask()
        time.sleep(1.8)
        w3, s3 = ask()
        time.sleep(1.8)
        w4, _s4 = ask()
        time.sleep(1.8)
        w5, _s5 = ask()
    finally:
        globals()["_VERIFY"] = was_v
        _BROKER_READERS.pop(("ibkr-paper", "rig-slow"), None)
    chk("THE BROKER'S WORD AS LAST READ (2026-11-06): with IBKR taking 1.5 s, the pane's ask answers at once - before the first word with the moment its read began, "
        "a second ask meanwhile starting no other read; then the last word (its own moment), its next read under way; a failed read said as the word",
        "pending" in w1 and "pending" in w2 and not _broker_said(w1) and w3.get("at") == "read 1" and _broker_said(w3) and w4.get("at") == "read 2" and "the gateway said no" in w5.get("error", "")
        and max(s1, s2, s3) < 0.2 and _SlowIbkr.reads >= 3, (w1, w2, w3, w4, w5, round(max(s1, s2, s3), 3), _SlowIbkr.reads))
    # A BOOK'S BROKER WORD IS KEYED BY THE LEDGERS IT IS JUDGED BESIDE (2026-11-28): a broker whose view takes 0.3 s, each read numbered -
    # without `beside` the last word as before; with it, only a word whose read was started by an ask beside the same, else pending with a read under way
    class _CountedIbkr:
        reads = 0

        def view(self):
            _CountedIbkr.reads += 1
            n = _CountedIbkr.reads
            time.sleep(0.3)
            return {"at": "read %d" % n, "orders": [], "fills": [], "positions": {}, "values": {}}
    was_v = globals()["_VERIFY"]
    globals()["_VERIFY"] = False
    _BROKER_READERS[("ibkr-paper", "rig-since")] = _CountedIbkr()
    try:
        ask_s = lambda beside: _broker_view("ibkr-paper", book="rig-since", beside=beside)
        ask_s(None)
        time.sleep(0.5)
        sa = ask_s(None)                                         # (a) read 1 served; read 2 starts, beside nothing
        time.sleep(0.5)
        sb = ask_s("K1")                                         # read 2 was not started beside K1: pending, read 3 starts beside K1
        sb_reading = _BROKER_WORDS[("view", "ibkr-paper", "rig-since")]["asking"] is not None
        time.sleep(0.5)
        sk1 = ask_s("K1")                                        # read 3, beside K1: served; read 4 starts beside K1
        sd1 = ask_s("K2")                                        # (b) the word read beside K1 is not K2's: pending, read 4 under way, no other read
        time.sleep(0.5)
        sd2 = ask_s("K2")                                        # (d) read 4, begun beside K1, landed after the ask moved to K2: still pending, read 5 starts beside K2
        time.sleep(0.5)
        reads5 = _CountedIbkr.reads                              # five reads begun so far: none started beside one under way
        sc = ask_s("K2")                                         # (c) read 5, begun beside K2: served to K2
    finally:
        globals()["_VERIFY"] = was_v
        _BROKER_READERS.pop(("ibkr-paper", "rig-since"), None)
        _BROKER_WORDS.pop(("view", "ibkr-paper", "rig-since"), None)
    chk("A BOOK'S BROKER WORD IS KEYED BY THE LEDGERS IT IS JUDGED BESIDE (2026-11-28): without beside the last word is served as before; a word read beside K1 is served to K1 "
        "and not to K2 (pending, a read under way); a read begun beside K1 that lands after the ask moved to K2 is still pending; the read begun beside K2 is served to K2",
        sa.get("at") == "read 1" and "pending" in sb and sb_reading and sk1.get("at") == "read 3" and "pending" in sd1 and "pending" in sd2 and sc.get("at") == "read 5" and reads5 == 5,
        (sa, sb, sb_reading, sk1, sd1, sd2, sc, reads5))
    # THE SEAM (2026-11-28, A BOOK'S BROKER WORD IS KEYED BY THE LEDGERS IT IS JUDGED BESIDE): through _books_view itself - two flat paper books
    # on one account in a folder of their own (the state and the books' home pointed there for the rig, their definitions handed in), their
    # ledgers written with ledger.append, IBKR a planted fake for each. Once judged, a record appended to the book's own ledger, then to its
    # mate's, makes the book's next answer the word on its way - no verdict, no headline from the broker - until a read begun beside the
    # ledgers as they now are judges again; and a record landing in the middle of the ask (written from inside the account layer's call)
    # makes that very answer the word on its way
    import account as _A, books as _B, ledger as _L, paths as _pp, scratch, rounds as _rounds_t

    class _FlatIbkr:
        reads = 0

        def view(self):
            _FlatIbkr.reads += 1
            n = _FlatIbkr.reads
            time.sleep(0.2)
            return {"at": "read %d" % n, "orders": [], "fills": [], "positions": {}, "values": {}}
    seam = Path(scratch.folder(prefix="orchard-seam-"))
    (seam / "defs").mkdir()
    was_v, was_state, was_books, was_defs, was_others = globals()["_VERIFY"], _pp.STATE, _pp.BOOKS, globals()["_books_defs"], _A.others_holdings
    _BROKER_READERS[("ibkr-paper", "rig-seam")] = _FlatIbkr()
    _BROKER_READERS[("ibkr-paper", "rig-mate")] = _FlatIbkr()
    globals()["_VERIFY"] = False
    _pp.STATE, _pp.BOOKS = seam, seam / "defs"
    rig_books = [_B.Book(name=nm, rule="saved:rig", res=_B.RES[0], list={"names": []}, slots=1, capital=100000.0, mode="ibkr-paper") for nm in ("rig-seam", "rig-mate")]   # the books' size is read by nothing here: the first the books know
    globals()["_books_defs"] = lambda: list(rig_books)
    landed = []

    def _others_with_a_write(*a, **k):                          # a record landing in the middle of the ask: written to the mate's ledger from inside the account layer's call, once
        if not landed:
            landed.append(1)
            _L.append(str(_books_root()), "rig-mate", {"t": "2026-11-27", "kind": "done"})
        return was_others(*a, **k)
    try:
        for nm in ("rig-seam", "rig-mate"):
            _L.append(str(_books_root()), nm, {"t": "2026-11-27", "kind": "pick", "names": []})
        the_book = lambda: next(b for b in _books_view()["books"] if b["name"] == "rig-seam")

        def judged_again():
            got, t_w = the_book(), time.time()
            while got["broker"]["verdict"] is None and time.time() - t_w < 10:
                time.sleep(0.1)
                got = the_book()
            return got
        first = the_book()
        judged1 = judged_again()
        _L.append(str(_books_root()), "rig-seam", {"t": "2026-11-27", "kind": "done"})
        own = the_book()                                         # the book's own ledger moved since the word on hand was read
        judged2 = judged_again()
        _L.append(str(_books_root()), "rig-mate", {"t": "2026-11-27", "kind": "done"})
        mate = the_book()                                        # the mate's ledger moved since the word on hand was read
        judged3 = judged_again()
        _A.others_holdings = _others_with_a_write
        under = the_book()                                       # a mate's record lands while this ask is judging
        _A.others_holdings = was_others
        judged4 = judged_again()
    finally:
        globals()["_VERIFY"], globals()["_books_defs"] = was_v, was_defs
        _A.others_holdings = was_others
        _pp.STATE, _pp.BOOKS = was_state, was_books
        for nm in ("rig-seam", "rig-mate"):
            _BROKER_READERS.pop(("ibkr-paper", nm), None)
            _BROKER_WORDS.pop(("view", "ibkr-paper", nm), None)
    waits_on = lambda b: "pending" in b["broker"]["view"] and b["broker"]["verdict"] is None and b["equity_now"] is None
    is_judged = lambda b: b["broker"]["verdict"] is not None and b["equity_now"] is not None
    chk("THE SEAM (2026-11-28, A BOOK'S BROKER WORD IS KEYED BY THE LEDGERS IT IS JUDGED BESIDE): through _books_view - the first ask pending, then judged against the fake's word; "
        "a record appended to the book's own ledger makes its next answer the word on its way, with no verdict and no headline from the broker; a read begun beside the ledgers as they are judges again",
        waits_on(first) and is_judged(judged1) and waits_on(own) and is_judged(judged2), (first["broker"], judged1["broker"], own["broker"], judged2["broker"]))
    chk("THE MATE (2026-11-28): a record appended to the account mate's ledger makes the book's next answer the word on its way, no verdict; a read begun beside the ledgers as they are judges again",
        waits_on(mate) and is_judged(judged3), (mate["broker"], judged3["broker"]))
    chk("UNDER THE ASK (2026-11-28): a mate's record landing while the ask judges (written from inside the account layer's call) makes that very answer the word on its way, no verdict; the next read judges again",
        landed == [1] and waits_on(under) and is_judged(judged4), (landed, under["broker"], judged4["broker"]))
    # WHAT A BOOK TAKES IS ITS STATE'S FACT (2026-12-11, a paper book halted two weeks with Resume greyed by the page's own copy of the rule):
    # THE SEAM - a halted paper book and a paused sim book in a folder of their own (the state and the books' home pointed there, their
    # definitions handed in, the verify stand-in for the broker: no adapter is made), their ledgers written with ledger.append. Through
    # _books_view and _books_cmd themselves: each served with what its replayed status takes, the mirror with none; the door queues what is
    # taken (the halted book's resume, to its mirror too) and refuses in words what is not (pause on the halted, pause on the paused)
    takes_at = Path(scratch.folder(prefix="orchard-takes-"))
    (takes_at / "defs").mkdir()
    was_v, was_state, was_books, was_defs = globals()["_VERIFY"], _pp.STATE, _pp.BOOKS, globals()["_books_defs"]
    globals()["_VERIFY"] = True
    _pp.STATE, _pp.BOOKS = takes_at, takes_at / "defs"
    rig_takes = [_B.Book(name="rig-halted", rule="saved:rig", res=_B.RES[0], list={"names": []}, slots=1, capital=100000.0, mode="ibkr-paper"),
                 _B.Book(name="rig-paused", rule="saved:rig", res=_B.RES[0], list={"names": []}, slots=1, capital=100000.0, mode="sim")]
    globals()["_books_defs"] = lambda: list(rig_takes)

    def refusal(nm, c):
        try:
            _books_cmd(nm, c)
            return None
        except ValueError as ex:
            return str(ex)
    try:
        _L.append(str(_books_root()), "rig-halted", {"t": "2026-12-10", "kind": "halt", "reason": "the rig's halt"})
        _L.append(str(_books_root()), "rig-paused", {"t": "2026-12-10", "kind": "cmd", "cmd": "pause"})
        served_t = {b["name"]: b for b in _books_view()["books"]}
        no_pause_h, no_pause_p = refusal("rig-halted", "pause"), refusal("rig-paused", "pause")
        took_h = _books_cmd("rig-halted", "resume")
        queued_h = [[c["cmd"] for c in _L.pending_commands(str(_books_root()), nm, _L.read(str(_books_root()), nm))] for nm in ("rig-halted", "rig-halted" + _B.MIRROR)]
        # A COMMAND IS ANSWERED WHERE IT IS PRESSED (2026-12-12): with the resume on its way, the book is served where it stands and where it heads,
        # what it takes asked of the heading - the ledger's words; the door judges the same: a second resume refused in words naming what is on its
        # way, a pause taken; the trader's last round served as its marker says (none written: none served)
        served_w = {b_["name"]: b_ for b_ in _books_view()["books"]}
        recs_w = _L.read(str(_books_root()), "rig-halted")
        word_w = _L.heading(_L.replay("rig-halted", 100000.0, recs_w).status, _L.pending_commands(str(_books_root()), "rig-halted", recs_w))
        second_r = refusal("rig-halted", "resume")
        took_p = (lambda why: {"refused": why} if why is not None else {"ok": True})(refusal("rig-halted", "pause"))   # taken when nothing refuses it (refusal queues what it does not refuse)
        served_p = {b_["name"]: b_ for b_ in _books_view()["books"]}
        trader_none = _books_view()["trader"]
        _pp.round_file(takes_at).parent.mkdir(parents=True, exist_ok=True)
        _pp.round_file(takes_at).write_text(json.dumps({"at": "2026-12-12 02:24:10", "epoch": time.time() - 30, "phase": "fills"}), encoding="utf-8")
        trader_w = _books_view()["trader"]
        # THE COMMAND FACTS (2026-12-12): with the commands on their way, counting stand-ins in the broker reader's and the quote reader's place -
        # five asks of the command facts start no read of either; one full ask starts the paper book's broker read
        asked = {"view": 0, "quote": 0}
        was_bv, was_bq = globals()["_broker_view"], globals()["_broker_quote"]
        globals()["_broker_view"] = lambda *a, **k: (asked.__setitem__("view", asked["view"] + 1), was_bv(*a, **k))[1]
        globals()["_broker_quote"] = lambda *a, **k: (asked.__setitem__("quote", asked["quote"] + 1), was_bq(*a, **k))[1]
        try:
            facts_n = [_books_view(facts=True) for _i in range(5)]
            asked_facts = dict(asked)
            full_f = _books_view()
            asked_full = dict(asked)
        finally:
            globals()["_broker_view"], globals()["_broker_quote"] = was_bv, was_bq
    finally:
        globals()["_VERIFY"], globals()["_books_defs"] = was_v, was_defs
        _pp.STATE, _pp.BOOKS = was_state, was_books
    h_, p_, m_ = served_t.get("rig-halted", {}), served_t.get("rig-paused", {}), served_t.get("rig-halted" + _B.MIRROR, {})
    chk("WHAT A BOOK TAKES IS ITS STATE'S FACT (2026-12-11), THE SEAM: through _books_view a halted book is served taking resume and remove, never pause; a paused book resume and remove; "
        "the halted book's mirror is served taking none",
        h_.get("status") == "halted" and h_.get("takes") == ["resume", "remove"] and p_.get("status") == "paused" and p_.get("takes") == ["resume", "remove"]
        and m_.get("mirror_of") == "rig-halted" and m_.get("takes") == [], {k: (v.get("status"), v.get("takes")) for k, v in served_t.items()})
    chk("THE DOOR (2026-12-11): resume for the halted book is queued, to its mirror too; pause for the halted book and for the paused one is refused in words that name the book, its status and what it takes",
        took_h.get("ok") is True and queued_h == [["resume"], ["resume"]]
        and no_pause_h is not None and all(w in no_pause_h for w in ("rig-halted", "halted", "resume", "remove", "pause"))
        and no_pause_p is not None and all(w in no_pause_p for w in ("rig-paused", "paused", "resume")), (took_h, queued_h, no_pause_h, no_pause_p))
    hw_, mw_ = served_w.get("rig-halted", {}), served_w.get("rig-halted" + _B.MIRROR, {})
    chk("A COMMAND IS ANSWERED WHERE IT IS PRESSED (2026-12-12), THE SEAM: a halted book with a resume on its way is served halted, heading where the ledger says (running) and taking what the ledger says the heading takes (pause, remove); "
        "the line served with its moment and its seconds; the mirror, the same line on its way, heads to running and takes none",
        hw_.get("status") == "halted" and hw_.get("heading") == word_w == "running" and hw_.get("takes") == _L.takes(word_w) == ["pause", "remove"]
        and [(c.get("cmd"), bool(c.get("at")), isinstance(c.get("waited_s"), int)) for c in hw_.get("pending", [])] == [("resume", True, True)]
        and mw_.get("heading") == "running" and [c.get("cmd") for c in mw_.get("pending", [])] == ["resume"] and mw_.get("takes") == [], {k: (v.get("status"), v.get("heading"), v.get("takes"), v.get("pending")) for k, v in served_w.items()})
    chk("THE DOOR (2026-12-12): a second resume is refused in words naming the book, the resume on its way and its moment, and what it takes; a pause is taken in, and the book then heads to paused",
        second_r is not None and all(w in second_r for w in ("rig-halted", "resume on its way since " + str(hw_.get("pending", [{}])[0].get("at", "?"))[11:], "pause or remove", "not resume"))
        and took_p.get("ok") is True and served_p.get("rig-halted", {}).get("heading") == "paused" and served_p.get("rig-halted", {}).get("takes") == ["resume", "remove"], (second_r, took_p, served_p.get("rig-halted", {}).get("heading")))
    fact_of = lambda b_: (b_.get("name"), b_.get("status"), b_.get("reason"), b_.get("heading"), b_.get("takes"), [(c.get("cmd"), c.get("at"), isinstance(c.get("waited_s"), int)) for c in b_.get("pending", [])])
    trader_of = lambda t_: None if t_ is None else (t_.get("at"), t_.get("phase"), t_.get("silent"), t_.get("wait_s"))
    chk("THE COMMAND FACTS (2026-12-12, /books/facts): five asks with a resume and a pause on their way start no broker read and no quote read, and each serves per book exactly the full reply's name, status, reason, heading, takes and pending (nothing else) and its trader; one full ask starts the paper book's broker read",
        asked_facts == {"view": 0, "quote": 0} and asked_full == {"view": 1, "quote": 0}
        and all([fact_of(x) for x in f_["books"]] == [fact_of(x) for x in full_f["books"]] and all(set(x) == {"name", "status", "reason", "heading", "takes", "pending"} for x in f_["books"]) and trader_of(f_["trader"]) == trader_of(full_f["trader"]) for f_ in facts_n)
        and any(x.get("pending") for x in full_f["books"]), (asked_facts, asked_full, [fact_of(x) for x in facts_n[0]["books"]], [fact_of(x) for x in full_f["books"]]))
    chk("THE TRADER'S LAST ROUND (2026-12-12): none served where no marker is written; the marker's moment and phase served as written, not silent at 30 s, with the wait between rounds",
        trader_none is None and trader_w is not None and trader_w.get("at") == "2026-12-12 02:24:10" and trader_w.get("phase") == "fills" and trader_w.get("silent") is False and 25 <= trader_w.get("age_s", 0) <= 40
        and trader_w.get("wait_s") == _rounds_t.ROUND_SECS, (trader_none, trader_w))
    # THE BROKER'S KEYS ARE SETTINGS, ITS KEY FILES THE INSTANCE'S (2026-10-02; settings 2026-12-18): invented live keys in the environment and
    # invented key files in a data folder - an instance whose state is that folder (the live machine: STATE = LOCAL) finds the keys whole; an
    # instance with its own state (a verify instance) finds no key files, whatever its environment and the data folder hold, and its Portfolio
    # pane says so; an instance given no keys says which settings to give, in a .env of a checkout that gives none. An old config.json beside
    # the key files is read by nothing. No planted value is in anything a probe printed. No probe reads the account: the pane is asked only
    # where it cannot open a session.
    import json as _json, subprocess as _sp, scratch, brokers
    data, own, bare = (Path(scratch.folder(prefix="orchard-ibkr-%s-" % k)) for k in ("data", "own", "bare"))
    (data / "ibkr").mkdir()
    for f_ in brokers.KEY_FILES:
        (data / "ibkr" / f_).write_text("rig-not-a-key\n", encoding="utf-8")
    planted_k = {"IBKR_LIVE_CONSUMER_KEY": "RIGKEYZQ31", "IBKR_LIVE_ACCESS_TOKEN": "rig-token-zq32", "IBKR_LIVE_ACCESS_TOKEN_SECRET": "rig-secret-zq33",
                 "IBKR_PAPER_USERNAME": "rig-user-zq34", "IBKR_PAPER_PASSWORD": "rig-pass-zq35"}
    (data / "ibkr" / "config.json").write_text(_json.dumps({"consumer_key": "RIGOLDZQ36", "access_token": "rig-old-zq37", "access_token_secret": "rig-old-zq38"}), encoding="utf-8")
    probe = ("import sys, json; sys.argv = ['serve.py', '8999', '--verify']; sys.path.insert(0, r'%s'); import serve, brokers, settings\n"
             "try:\n    k = brokers.live_keys(root=r'%s', needed=True); got = 'whole' if sorted(k) == sorted(brokers.LIVE_KEYS + ('IBKR_LIVE_REALM',)) and k['IBKR_LIVE_CONSUMER_KEY'] == 'RIGKEYZQ31' else 'other'\n"
             "except settings.Missing as e:\n    got = 'missing: ' + str(e)\n"
             "pane = None if got == 'whole' else serve._portfolio(root=r'%s')\n"
             "try:\n    serve._books_new({'mix': 'no-such-mix-zq', 'capital': '1000', 'mode': 'ibkr-paper'}); made = 'made'\n"
             "except ValueError as e:\n    made = str(e)\n"
             "print(json.dumps([got, pane, brokers.gateway_here(root=r'%s'), brokers.offered(root=r'%s'), made]))") % (str(HERE), str(bare), str(bare), str(bare), str(bare))

    def sees(env_extra):
        env = {k: v for k, v in os.environ.items() if k != "ORCHARD_STATE" and k not in settings.NAMES}
        env.update(env_extra)
        r = _sp.run([sys.executable, "-c", probe], cwd=str(HERE), env=env, capture_output=True, text=True, timeout=120)
        return r.stdout + r.stderr, (r.stdout.strip().splitlines() or ["null"])[-1]
    live_out, live_view = sees(dict(planted_k, ORCHARD_LOCAL=str(data)))
    verify_out, verify_view = sees(dict(planted_k, ORCHARD_LOCAL=str(data), ORCHARD_STATE=str(own)))
    none_out, none_view = sees({"ORCHARD_LOCAL": str(data)})
    paper_out, paper_view = sees({"ORCHARD_LOCAL": str(data), "IBKR_PAPER_USERNAME": planted_k["IBKR_PAPER_USERNAME"], "IBKR_PAPER_PASSWORD": planted_k["IBKR_PAPER_PASSWORD"]})
    half = Path(scratch.folder(prefix="orchard-ibkr-half-"))
    (half / "ibkr").mkdir()
    for f_ in brokers.KEY_FILES[:-1]:                # the last key file not there
        (half / "ibkr" / f_).write_text("rig-not-a-key\n", encoding="utf-8")
    livek = {k: v for k, v in planted_k.items() if k in brokers.LIVE_KEYS}
    half_out, half_view = sees(dict(livek, ORCHARD_LOCAL=str(half)))
    lv, vv, nv, pv, hv = (_json.loads(x) if x.startswith("[") else [x, None, None, {}, None] for x in (live_view, verify_view, none_view, paper_view, half_view))
    chk("THE BROKER'S KEYS ARE SETTINGS, ITS KEY FILES THE INSTANCE'S: the live machine (state = its data folder) finds the keys whole, from the settings and not the old config.json beside them; it runs the gateway (the paper login given)",
        lv[0] == "whole" and lv[2] is True, live_out[-400:])
    chk("...a verify instance (its own state) finds no key files whatever its environment gives: its Portfolio pane refuses by the offer's own words, naming the files and its own folder",
        vv[0].startswith("missing: the live account's keys: given, but dh_prime.txt") and str(own) in vv[0] and (vv[1] or {}).get("error") == vv[3].get("portfolio") and "given, but dh_prime.txt" in (vv[1] or {}).get("error", ""), verify_out[-400:])
    chk("...an instance given none: its Portfolio pane refuses by the offer's words, naming the three settings, the .env and the page that describes them; it runs no gateway",
        (nv[1] or {}).get("error") == nv[3].get("portfolio") and (nv[1] or {}).get("error", "").startswith("needs the live account's keys: not given - put IBKR_LIVE_CONSUMER_KEY=... and IBKR_LIVE_ACCESS_TOKEN=... and IBKR_LIVE_ACCESS_TOKEN_SECRET=... in " + str(bare / ".env"))
        and "docs/settings.md" in nv[1]["error"] and "hint" not in nv[1] and nv[2] is False, none_out[-400:])
    chk("WHAT EACH BROKER THING NEEDS IS ONE ANSWER (brokers.offered, 2026-12-19): a bare checkout offers sim alone - the Portfolio pane and both IBKR modes say what is not given, by name; /books/new refuses a paper book in those words",
        set(nv[3]) == {"sim", "portfolio", "ibkr-paper", "ibkr-live"} and nv[3]["sim"] is None and all(nv[3][t] for t in ("portfolio", "ibkr-paper", "ibkr-live"))
        and "IBKR_PAPER_USERNAME=... and IBKR_PAPER_PASSWORD=..." in nv[3]["ibkr-paper"] and nv[3]["ibkr-live"] == nv[3]["portfolio"] and nv[4].startswith("a book in the mode ibkr-paper needs the paper account's login: not given - put IBKR_PAPER_USERNAME=... and IBKR_PAPER_PASSWORD=..."), (nv[3:], none_out[-400:]))   # (/books/new reads this checkout's .env: its words name that file)
    chk("...the paper login alone: sim and ibkr-paper offered (/books/new goes on to the mix, refused for its own reason), the Portfolio pane and ibkr-live not",
        pv[3].get("sim") is None and pv[3].get("ibkr-paper") is None and pv[3].get("portfolio") and pv[3].get("ibkr-live") and "IBKR_LIVE_CONSUMER_KEY" in pv[3]["portfolio"] and "needs" not in str(pv[4]) and pv[4] != "made", (pv[3:], paper_out[-400:]))
    chk("...the live keys with a key file not there: the Portfolio pane and ibkr-live name that file and the folder it goes in, and only it; ibkr-paper names the login",
        all(brokers.KEY_FILES[-1] in hv[3].get(t, "") and str(half / "ibkr") in hv[3].get(t, "") and not any(f_ in hv[3].get(t, "") for f_ in brokers.KEY_FILES[:-1]) for t in ("portfolio", "ibkr-live"))
        and "IBKR_PAPER_USERNAME" in (hv[3].get("ibkr-paper") or "") and hv[3].get("sim") is None, (hv[3:], half_out[-400:]))
    chk("...the whole (the live machine): every thing offered", lv[3] == {"sim": None, "portfolio": None, "ibkr-paper": None, "ibkr-live": None}, (lv[3:], live_out[-400:]))
    chk("...and no planted value, nor an old file's, is in anything a probe printed", not [v for v in list(planted_k.values()) + ["RIGOLDZQ36", "rig-old-zq37", "rig-old-zq38"] if v in live_out + verify_out + none_out + paper_out + half_out])
    # THE ALERT BAR: /datastatus carries the alerts the supervisor's status names the owner's, in their words as they stand - never another
    # active alert, never an event's older words; none where there is no supervisor (a verify instance's own state); an unreadable status is a line
    st_on, st_none, st_bad = (Path(scratch.folder(prefix="orchard-alerts-")) for _ in range(3))
    (st_on / "supervisor").mkdir(); (st_bad / "supervisor").mkdir()
    import supervisor as _sup_a                     # the status written under the supervisor's own word for the owner's alerts (supervisor.OWNER), as its build_status writes it
    (st_on / "supervisor" / "status.json").write_text(_json.dumps({"notify": {"active": ["book alpha halted", "service level missed"], _sup_a.OWNER: [
        {"key": "book alpha halted", "text": "IBKR refused. WHAT RESUMES IT: resume from the pane."}]}, "events": [
        {"at": "01:00", "key": "book alpha halted", "text": "old"}, {"at": "02:00", "key": "service level missed", "text": "25.1 s"}]}), encoding="utf-8")
    (st_bad / "supervisor" / "status.json").write_text("{half", encoding="utf-8")
    probe_a = "import sys, json; sys.argv = ['serve.py', '8999', '--verify']; sys.path.insert(0, r'%s'); import serve; print(json.dumps(serve._alerts()))" % str(HERE)

    def alerts_in(state):
        import paths as _pt_a
        env = dict(os.environ, ORCHARD_LOCAL=str(_pt_a.LOCAL), ORCHARD_STATE=str(state))   # the rig's own root handed down: a child never falls back to the checkout's .local
        r = _sp.run([sys.executable, "-c", probe_a], cwd=str(HERE), env=env, capture_output=True, text=True, timeout=120)
        return _json.loads((r.stdout.strip().splitlines() or ["null"])[-1])
    a_on, a_none, a_bad = alerts_in(st_on), alerts_in(st_none), alerts_in(st_bad)
    chk("the alert bar's lines: the alerts the status names the owner's, in their words as they stand (the sessions' alert beside it and an event's older words not shown); none without a supervisor; an unreadable status is a line",
        a_on == [{"key": "book alpha halted", "text": "IBKR refused. WHAT RESUMES IT: resume from the pane."}] and a_none == []
        and len(a_bad) == 1 and a_bad[0]["key"] == "the supervisor's status cannot be read", str((a_on, a_none, a_bad)))
    # AN INSTANCE THAT DOES NO DATA WORK SAYS WHERE ITS DATA REACHES: a verify instance's /datastatus is refresh.reach (no fact of the work,
    # no failure of it, no retry), the live server's the status its refresh process wrote
    import refresh as _rf_d
    was_d = (globals()["_VERIFY"], _rf_d.reach, _rf_d.served, _rf_d.status, globals()["_alerts"])
    _rf_d.reach = lambda: {"state": "current", "from": "the reach"}
    _rf_d.served = lambda: {"state": "syncing", "from": "the refresh's file", "retry_s": 300, "note": "no dataset yet — the store holds 1500 of 2167 sessions"}
    _rf_d.status = lambda *a, **k: {"state": "failed", "from": "the work's status", "retry_s": 300}
    globals()["_alerts"] = lambda: []
    srv_d = _Counted(("127.0.0.1", 0), partial(Handler, directory=str(HERE)))
    Thread(target=srv_d.serve_forever, daemon=True).start()
    seen_d = {}
    key_was_d, root_was_d = os.environ.pop("POLYGON_API_KEY", None), settings.ROOT
    os.environ["POLYGON_API_KEY"] = "rig-key-zq70"                           # the world's making has what it needs: the reply is the moment's
    try:
        for verify_d in (True, False):
            globals()["_VERIFY"] = verify_d
            c_d = http.client.HTTPConnection("127.0.0.1", srv_d.server_address[1], timeout=10)
            c_d.request("GET", "/datastatus")
            seen_d[verify_d] = _json.loads(c_d.getresponse().read())
            c_d.close()
            said_d = []
            Handler._no_dataset(type("an asker", (), {"_error": lambda self_, e, code=500, **more: said_d.append((_failure(e), code, more.get("status")))})(), FileNotFoundError("no world on disk (rigged)"))
            seen_d["no dataset", verify_d] = said_d[0][2]
            seen_d["no dataset said", verify_d] = said_d[0][:2]
        _rf_d.served = lambda: {"state": "failed", "from": "the refresh's file", "note": "edgar failed: RuntimeError: [Errno 2] No such file or directory: 'facts.json' (rigged) — retries every 5 min"}
        os.environ.pop("POLYGON_API_KEY")
        settings.ROOT = Path(scratch.folder(prefix="orchard-serve-settings-"))   # the settings read from a folder of the rig's own: whatever the checkout's .env gives, only the rig's lines are given here

        def no_dataset_said():
            said_ = []
            Handler._no_dataset(type("an asker", (), {"_error": lambda self_, e, code=500, **more: said_.append((_failure(e), code))})(), FileNotFoundError("no world on this machine yet: [Errno 2] No such file or directory: 'facts.json' (rigged)"))
            import world as _w_nd
            seen_d.setdefault("the world's absence met on any route", []).append(_failure(_w_nd.NoWorldYet("no world on this machine yet: [Errno 2] No such file or directory: 'facts.json' (rigged)")))
            return said_[0]
        seen_d["the key not given"] = no_dataset_said()
        (settings.ROOT / ".env").write_text("POLYGON_API_KEY=rig-key-zq71\n", encoding="utf-8")
        seen_d["the key given in the file"] = no_dataset_said()
        (settings.ROOT / ".env").write_text("", encoding="utf-8")
        os.environ["POLYGON_API_KEY"] = "rig-key-zq72"
        seen_d["the key given in the environment"] = no_dataset_said()
        os.environ.pop("POLYGON_API_KEY")
        (settings.ROOT / ".env").write_text("POLYGON_API_KEY rig-key-zq73\n", encoding="utf-8")
        seen_d["the settings file unreadable"] = no_dataset_said()
    finally:
        globals()["_VERIFY"], _rf_d.reach, _rf_d.served, _rf_d.status, globals()["_alerts"] = was_d
        settings.ROOT = root_was_d
        os.environ.pop("POLYGON_API_KEY", None)
        if key_was_d is not None:
            os.environ["POLYGON_API_KEY"] = key_was_d
        srv_d.shutdown(); srv_d.server_close()
    chk("AN INSTANCE THAT DOES NO DATA WORK SAYS WHERE ITS DATA REACHES: a verify instance's /datastatus and its no-dataset reply are the reach, with no retry; the live server's the refresh's file",
        seen_d[True].get("from") == "the reach" and "retry_s" not in seen_d[True] and seen_d[False].get("from") == "the refresh's file"
        and seen_d["no dataset", True].get("from") == "the reach" and seen_d["no dataset", False].get("from") == "the refresh's file", str(seen_d))
    # /datastatus IS THE REFRESH'S COMPOSED STATUS OF ITS TWO FILES: the data's facts and the work under way, composed by refresh.composed alone
    import scratch
    import paths as _paths_d
    st_was_d, was_v = _paths_d.STATE, (globals()["_VERIFY"], globals()["_alerts"])
    _paths_d.STATE = Path(scratch.folder(prefix="orchard-serve-datastatus-"))
    data_d = {"state": "current", "note": "", "world_through": "2026-08-17", "store": {"through": "2026-08-18"}, "facts": {"present": 1}, "error": None}
    work_d = [{"work": "the pass", "since": "2026-12-15T10:00:00", "step": "build", "state": "building", "count": {"done": 3, "total": 9, "unit": "securities identified", "since": "2026-12-15T10:00:05"}},
              {"work": "a size's cube", "since": "2026-12-15T10:01:00", "step": "laying from nothing", "state": None, "count": None}]
    fileio.write_json(_rf_d.state_file("status"), data_d)
    fileio.write_json(_rf_d.state_file("work"), work_d)
    srv_c = _Counted(("127.0.0.1", 0), partial(Handler, directory=str(HERE)))
    Thread(target=srv_c.serve_forever, daemon=True).start()
    try:
        globals()["_VERIFY"], globals()["_alerts"] = False, (lambda: [])
        c_c = http.client.HTTPConnection("127.0.0.1", srv_c.server_address[1], timeout=10)
        c_c.request("GET", "/datastatus")
        got_c = _json.loads(c_c.getresponse().read())
        c_c.close()
    finally:
        globals()["_VERIFY"], globals()["_alerts"] = was_v
        _paths_d.STATE = st_was_d
        srv_c.shutdown(); srv_c.server_close()
    chk("/datastatus IS THE REFRESH'S COMPOSED STATUS OF ITS TWO FILES: for the same data's facts and work under way it answers what refresh.composed does, and nothing of them besides",
        {k: v for k, v in got_c.items() if k not in ("brokers", "alerts", "events_at", "feed_behind", "feed_delay_ms", "settle_ms")} == _rf_d.composed(data_d, work_d) and got_c.get("state") == "building", str(got_c))
    chk("/datastatus CARRIES WHAT EACH BROKER THING NEEDS: brokers.offered as it stands, every thing in one shape - the page's one list",
        got_c.get("brokers") == brokers.offered() and set(got_c.get("brokers") or {}) == set(brokers.THINGS), got_c.get("brokers"))
    chk("NO DATASET YET SAYS WHERE THE DATA STANDS, IN ITS WORDS: the reply is born of the moment (503, transient - the page holds its start and asks again, saying "
        "the words in its one line) and its words carry the status's own note - the data's, how far the work has come being the chip's from the work list - where it has one, and none where it has none",
        seen_d["no dataset said", False] == ({"error": "no dataset yet: no world on disk (rigged) - no dataset yet — the store holds 1500 of 2167 sessions", "transient": True}, 503)
        and seen_d["no dataset said", True] == ({"error": "no dataset yet: no world on disk (rigged)", "transient": True}, 503), str({k: v for k, v in seen_d.items() if "said" in str(k)}))
    told_d = settings.sentence(("POLYGON_API_KEY",), settings.machine_file())
    chk("A MISSING SETTING IS SAID IN A SENTENCE: where the world's making needs a setting not given (refresh.waits_on_person, asked now), the no-dataset reply is person, "
        "still of the moment (asked again, so the page goes on once it is given), and its words are the settings' own sentence alone - the setting's title and name, the "
        "machine's .env, its example line - never the world's absence it leaves, the status's words or a raw error",
        seen_d["the key not given"] == ({"error": told_d, "transient": True, "person": True}, 503)
        and all(w in told_d for w in (settings.TABLE["POLYGON_API_KEY"].title, "(POLYGON_API_KEY)", str(settings.machine_file()), settings.TABLE["POLYGON_API_KEY"].example))
        and not any(w in told_d for w in ("[Errno", "Traceback", "RuntimeError", "no dataset yet", "retries every")), str(seen_d.get("the key not given")))
    chk("...and given - in the settings file or in the process's environment - the reply is the ordinary one of the moment: the world's absence and the status's words, not person, and no value in it",
        all(seen_d[k] == ({"error": "no dataset yet: no world on this machine yet: [Errno 2] No such file or directory: 'facts.json' (rigged) - edgar failed: RuntimeError: [Errno 2] No such file or directory: 'facts.json' (rigged) — retries every 5 min",
                           "transient": True}, 503) for k in ("the key given in the file", "the key given in the environment")),
        str({k: seen_d.get(k) for k in ("the key given in the file", "the key given in the environment")}))
    raw_nd = "NoWorldYet: no world on this machine yet: [Errno 2] No such file or directory: 'facts.json' (rigged)"
    chk("...AND ON EVERY ROUTE: the world's absence met anywhere (world.NoWorldYet through the one door, _failure) is the same sentence, person, while the key is not given; "
        "given, its own words of the moment",
        seen_d.get("the world's absence met on any route", [None] * 4)[:3] == [{"error": told_d, "transient": True, "person": True}, {"error": raw_nd, "transient": True}, {"error": raw_nd, "transient": True}],
        str(seen_d.get("the world's absence met on any route")))
    chk("...and a settings file that cannot be read waits on a person too: its own words (the file and the line's number, never the line), person",
        seen_d["the settings file unreadable"][0].get("person") is True and "line 1" in seen_d["the settings file unreadable"][0]["error"] and "zq73" not in seen_d["the settings file unreadable"][0]["error"],
        str(seen_d.get("the settings file unreadable")))
    # THE LISTEN QUEUE (2026-10-03): a burst of 40 new connections while three threads keep the interpreter busy - none refused
    import threading as _th, socket as _so
    srv4 = _Server(("127.0.0.1", 0), partial(Handler, directory=str(HERE)))
    srv4.daemon_threads = True
    _th.Thread(target=srv4.serve_forever, daemon=True).start()
    busy = [True]

    def _hog():
        x = 0
        while busy[0]:
            for i in range(200000):
                x += i * i
    for _ in range(3):
        _th.Thread(target=_hog, daemon=True).start()
    refused = []; done = []; go = _th.Event()

    def _client():
        go.wait()
        try:
            c = _so.create_connection(("127.0.0.1", srv4.server_address[1]), timeout=20)
            c.sendall(b"GET /ping HTTP/1.1\r\nHost: 127.0.0.1:%d\r\nConnection: close\r\n\r\n" % srv4.server_address[1])
            done.append(c.recv(12)); c.close()
        except ConnectionRefusedError:
            refused.append(1)
    cl = [_th.Thread(target=_client) for _ in range(40)]
    for t in cl:
        t.start()
    go.set()
    for t in cl:
        t.join()
    busy[0] = False
    srv4.shutdown(); srv4.server_close()
    class _HandChild(http.server.BaseHTTPRequestHandler):           # a compute child that answers as another version would
        def do_GET(self):
            self.send_response(200)
            self.send_header("Content-Length", "2")
            self.send_header("X-Orchard-Code", "the child's code")
            self.send_header("X-Orchard-Made", "7")
            self.end_headers()
            self.wfile.write(b"{}")

        def log_message(self, *args):
            pass

    hand_child = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _HandChild)
    Thread(target=hand_child.serve_forever, daemon=True).start()
    global _POOL
    was_pool = _POOL
    _POOL = _Pool(None, 1)
    _POOL.add("candles", hand_child.server_address[1], ready=True)
    named = _Server(("127.0.0.1", 0), partial(Handler, directory=str(HERE)))
    Thread(target=named.serve_forever, daemon=True).start()
    try:
        cn = http.client.HTTPConnection("127.0.0.1", named.server_address[1], timeout=10)
        cn.request("GET", "/candles?ticker=A")
        forwarded = cn.getresponse()
        forwarded.read()
        cn.request("GET", "/ping")
        own = cn.getresponse()
        own.read()
        cn.request("GET", "/subsectors.json")
        filed = cn.getresponse()
        filed.read()
        cn.close()
    finally:
        _POOL = was_pool
        hand_child.shutdown()
        named.shutdown()
    # A REPLY READS NO MODULE ANOTHER THREAD IS STILL MAKING: while one thread imports a module, the process's table of modules holds it half
    # made; a reply's count of the runs made is read from the kept layer the process loaded whole, never from that table
    import types as _types
    made_srv = _Server(("127.0.0.1", 0), partial(Handler, directory=str(HERE)))
    Thread(target=made_srv.serve_forever, daemon=True).start()
    import kept as whole_kept                                       # the kept layer itself, loaded whole
    sys.modules["kept"] = _types.ModuleType("kept")                 # the kept layer as another thread's import of it has begun: nothing of it defined yet
    try:
        c_ = http.client.HTTPConnection("127.0.0.1", made_srv.server_address[1], timeout=10)
        try:
            c_.request("GET", "/ping")
            r_ = c_.getresponse()
            r_.read()
            half = (r_.status, r_.getheader("X-Orchard-Made"))
        except (http.client.HTTPException, OSError) as e_:
            half = ("no reply", type(e_).__name__)                    # the reply's own failure could not be said either: the connection closed
        c_.close()
    finally:
        sys.modules["kept"] = whole_kept
        made_srv.shutdown()
    chk("A REPLY READS NO MODULE ANOTHER THREAD IS STILL MAKING: with the kept layer half made in the table of modules, as another thread's import holds it, a reply answers "
        "and names the runs this process made",
        half == (204, str(whole_kept.MADE[0])), half)
    # AN INSTANCE THAT YIELDS STARTS NO WORK WHILE THE SUPERVISOR RUNS: through a real server whose work is counted, the reader a stand-in
    import itertools as _it

    class _WorkCounted(Handler):
        worked = []

        def _get(self):
            _WorkCounted.worked.append(self.path)
            self._reply(b"{}", code=200)
    gate_said = _sd.Doing("under way", "gate", "b" * 40, "2026-01-02 03:04:05", "the supervisor's gate for bbbbbbb runs, since 2026-01-02 03:04:05")
    now_said = {"d": gate_said}
    tick = _it.count()
    yields_was = _sd.yields
    y_srv = _Server(("127.0.0.1", 0), partial(_WorkCounted, directory=str(HERE)))
    Thread(target=y_srv.serve_forever, daemon=True).start()

    def _y_get(path):
        c_ = http.client.HTTPConnection("127.0.0.1", y_srv.server_address[1], timeout=10)
        try:
            c_.request("GET", path)
            r_ = c_.getresponse()
            b_ = r_.read()
            return r_.status, (json.loads(b_) if b_[:1] == b"{" else None)
        finally:
            c_.close()
    try:
        _sd.yields = _sd.Yield(True, read=lambda: now_said["d"], clock=lambda: next(tick) * _sd.KEEP_S)
        held_r = _y_get("/strategies")
        held_worked = list(_WorkCounted.worked)
        file_r = _y_get("/index.html")[0]
        now_said["d"] = _sd.Doing("does not say", None, None, None, "the supervisor at x does not say what it is doing")
        silent_r = _y_get("/strategies")
        now_said["d"] = _sd.Doing("nothing under way", None, None, None, "the supervisor says no gate, landing or nightly runs")
        free_r = _y_get("/strategies")
        now_said["d"] = gate_said
        _sd.yields = _sd.Yield(False, read=lambda: now_said["d"])
        other_r = _y_get("/strategies")
    finally:
        _sd.yields = yields_was
        y_srv.shutdown()
    chk("AN INSTANCE THAT YIELDS STARTS NO WORK WHILE THE SUPERVISOR RUNS A GATE, A LANDING OR THE NIGHTLY: a read is answered 503 'waiting: ...' with the run "
        "named, transient (the pane says it and asks again), and nothing is computed; a file of the page is served; a supervisor that does not say holds it too; "
        "nothing under way, the read is computed; an instance that does not yield computes under a gate",
        held_r[0] == 503 and held_r[1].get("transient") is True and held_r[1]["error"].startswith("waiting: the supervisor's gate for bbbbbbb runs")
        and held_r[1]["waiting"]["sha"] == "b" * 40 and held_worked == [] and file_r == 200 and silent_r[0] == 503
        and free_r[0] == 200 and other_r[0] == 200 and _WorkCounted.worked == ["/index.html", "/strategies", "/strategies"], (held_r, held_worked, file_r, silent_r, free_r, other_r, _WorkCounted.worked))
    # THE USER'S PAGE OPENS (2026-11-07): ring frames naming two browsers' page lives, asks marked X-Page-Open and one not, through a real server; the warm's reading of them
    import gzip as _gz
    import landing as _landing_mod
    import paths as _pto
    import scratch

    rig_lives = ("abc123", "def456", "zz9999", "lzzz9999")

    def _machine_state(st):                                  # the rig's pages in the machine's state: an open of one of its lives, a ring frame of one (the user's own pages write there meanwhile, and are not looked at)
        try:
            opens_ = fileio.read_json(Path(st) / "opens.json")
        except FileNotFoundError:
            opens_ = {}
        ring_ = Path(st) / "ring" / "pages"
        return (sorted(k for k, o in opens_.items() if o.get("life") in rig_lives or any(k.endswith(l_) for l_ in rig_lives)),
                sorted(q.name for q in ring_.glob("*/*.json.gz") if any(q.name.endswith("-%s.json.gz" % l_) for l_ in rig_lives)) if ring_.exists() else [])
    state_was = _pto.STATE
    _pto.STATE = Path(scratch.folder(prefix="orchard-opens-"))   # THE RIG LAYS ITS OWN STATE: its pages' opens and frames in a folder of its own, never the machine's (it once wrote two hand-made browsers into the machine's opens and ring)
    opens_srv = _Server(("127.0.0.1", 0), partial(Handler, directory=str(HERE)))
    Thread(target=opens_srv.serve_forever, daemon=True).start()
    _LIVES.clear()

    def _frame(browser, life):
        c_ = http.client.HTTPConnection("127.0.0.1", opens_srv.server_address[1], timeout=10)
        c_.request("POST", "/ring?browser=%s&page=%s" % (browser, life), body=_gz.compress(json.dumps({"window": {"boot": True}}).encode()), headers={"Content-Type": "application/octet-stream"})
        c_.getresponse().read()
        c_.close()

    def _asked(path, opening=True):
        c_ = http.client.HTTPConnection("127.0.0.1", opens_srv.server_address[1], timeout=30)
        c_.request("GET", path, headers={"X-Page-Open": "1"} if opening else {})
        c_.getresponse().read()
        c_.close()
    try:
        _frame("laptop", "abc123")
        _asked("/window?set=sp500&job=jabc123-1")
        _asked("/vocab?subjects=1&job=lzabc123-2")
        _asked("/saved?job=jabc123-3", opening=False)
        first = fileio.read_json(_opens_file())
        _frame("laptop", "def456")
        _asked("/window?set=world&job=jdef456-1")
        _asked("/vocab?subjects=1&job=lzzz9999-1")
        before_named = sorted(fileio.read_json(_opens_file()))
        _frame("desktop", "zz9999")
        after = fileio.read_json(_opens_file())
        warm_reads = _landing_mod.newest_page_opens()
        _opens_file().unlink()
        none_yet = _landing_mod.newest_page_opens()
        _opens_file().write_text("{not json", encoding="utf-8")
        try:
            _landing_mod.newest_page_opens()
            unreadable = "read as no pages"
        except ValueError as ex_:
            unreadable = "travels up: %s" % type(ex_).__name__
    finally:
        opens_srv.shutdown()
        _pto.STATE = state_was
        _LIVES.clear()
    machine_after = _machine_state(state_was)
    chk("THE USER'S PAGE OPENS (2026-11-07: a release is fit only once it answers what the page asks when it opens): each browser's newest open, its marked asks alone "
        "with their job left off; a new page life replaces the browser's older open; an ask whose life no frame has named yet waits under its job and moves "
        "to its browser when one does; the warm asks exactly those",
        first == {"laptop": {"life": "abc123", "at": (first.get("laptop") or {}).get("at"), "asks": ["/window?set=sp500", "/vocab?subjects=1"]}}
        and before_named == ["laptop", "life lzzz9999"] and (after.get("laptop") or {}).get("asks") == ["/window?set=world"] and (after.get("desktop") or {}).get("asks") == ["/vocab?subjects=1"]
        and sorted(after) == ["desktop", "laptop"]
        and warm_reads == [("open", "desktop's page open", "/vocab?subjects=1"), ("open", "laptop's page open", "/window?set=world")],
        (first, before_named, after, warm_reads))
    chk("...the warm reads no file as no page opened yet, and a file it cannot read as an error that travels up; and the rig wrote nothing of the machine's - its opens file "
        "and its page ring hold no page of the rig's", none_yet == [] and unreadable.startswith("travels up") and machine_after == ([], []),
        (none_yet, unreadable, machine_after))
    # THE COMPUTE PROCESSES (2026-11-07): the pool's choice, on members made by hand, then members started for real
    started = []
    hp = _Pool(lambda family: (started.append(family), (9000 + len(started), None))[1], 4)
    hp.add("clustering", 1, ready=True); hp.add("clustering", 2, ready=True)
    ret, beta = _work_key("/derive?name=return&set=sp500&b=1&job=x"), _work_key("/derive?name=beta&set=sp500&b=1&job=y")
    p_ret = hp.take("clustering", ret, "j-ret")
    p_beta = hp.take("clustering", beta, "j-beta")
    p_ret2 = hp.take("clustering", _work_key("/derive?name=return&set=sp500&b=2&job=z"), "j-ret2")
    time.sleep(0.2)
    grew = list(started)
    jobs_in = (hp.port_of("j-ret"), hp.port_of("j-beta"))
    for p_, w_, j_ in ((p_ret, ret, "j-ret"), (p_beta, beta, "j-beta"), (p_ret2, ret, "j-ret2")):
        hp.give(p_, "clustering", w_, j_)
    p_beta_again = hp.take("clustering", beta)
    hp.give(p_beta_again, "clustering", beta)
    chk("THE COMPUTE PROCESSES (2026-11-07, the user's asks waited on each other inside one interpreter per family): two works at once on two processes - the minute's return and beta "
        "side by side; the same work at another moment where it ran (one build, its memory warm); none idle left - one more started; a job's process known while it runs, "
        "forgotten after; a work asked again goes home",
        p_ret != p_beta and p_ret2 == p_ret and grew == ["clustering"] and jobs_in == (p_ret, p_beta) and hp.port_of("j-ret") is None and p_beta_again == p_beta,
        (p_ret, p_beta, p_ret2, grew, jobs_in, p_beta_again))
    hp3 = _Pool(lambda family: (started.append(family), (9200 + len(started), None))[1], 4)
    hp3.add("engine", 1, ready=True); hp3.add("engine", 2, ready=True); hp3.add("engine", 3, ready=True)
    pane_w = _work_key("/backtest?strategy=mix&name=every%20sector%20pair&mixv=a1&t0=1&t1=2&res=4h&benchmark=QQQ&job=p")
    chart_w = _work_key("/backtest?strategy=mix&name=every%20sector%20pair&mixv=a1&t0=1&t1=2&res=4h&benchmark=QQQ&view=chart&job=c")
    p_pane = hp3.take("engine", pane_w, "j-pane")
    p_chart = hp3.take("engine", chart_w, "j-chart")                  # asked at once, as the page asks them when it opens
    p_other = hp3.take("engine", _work_key("/backtest?strategy=mix&name=another&res=4h&view=chart&job=o"), "j-other")
    chk("A STRATEGY'S PANE AND ITS CHART ARE ONE WORK: asked at once they go to one process, where the runs they both read are made once and kept, and another strategy's chart "
        "goes to another (the chart had gone to a process that had never read the mix's runs, 5.1 s against the pane's 0.2 s)",
        pane_w == chart_w and p_chart == p_pane and p_other != p_pane, (pane_w, chart_w, p_pane, p_chart, p_other))
    hp2 = _Pool(lambda family: (started.append(family), (9100 + len(started), None))[1], 3)
    hp2.add("world", 1, ready=True); hp2.add("world", 2, ready=True); hp2.add("world", 3, ready=True)
    taken = [hp2.take("world", "w%d" % k) for k in range(4)]
    time.sleep(0.2)
    chk("...never more processes than the machine runs at once: at the cap a fourth work waits where the work load is least, and nothing more is started",
        len(set(taken[:3])) == 3 and taken[3] in taken[:3] and started == ["clustering"], (taken, started))
    import subprocess as _sp2
    import rig_release

    def _real(family):
        s_ = socket.socket(); s_.bind(("127.0.0.1", 0)); cport = s_.getsockname()[1]; s_.close()
        return cport, _sp2.Popen(rig_release.as_it_is("--compute", cport), env=dict(os.environ, ORCHARD_SUP_PID=procs.said(procs.me()), ORCHARD_FAMILY=family),
                                 cwd=str(HERE), stdout=_sp2.DEVNULL, stderr=_sp2.DEVNULL)
    # ...WHAT A BURST STARTED GOES ONCE IT IS OVER (2026-11-09): on members made by hand, the clock handed in
    hp3 = _Pool(None, 8)
    for p_ in (1, 2, 3, 4):
        hp3.add("candles", p_, ready=True)
    busy_ = hp3.take("candles", "w-busy")
    hp3._home[("candles", "w-old")] = [m_ for m_ in (1, 2, 3, 4) if m_ != busy_][0]   # the work an idle member last served
    soon_ = hp3.retire(time.monotonic() + 1)
    late_ = hp3.retire(time.monotonic() + _Pool.RETIRE_S + 1)
    again_ = hp3.retire(time.monotonic() + 2 * _Pool.RETIRE_S)
    left_ = sorted(m_[0] for m_ in hp3._members["candles"])
    chk("...WHAT A BURST STARTED GOES ONCE IT IS OVER: a member idle for RETIRE_S beyond the family's KEEP is stopped, the longest idle first; one serving an ask and the KEEP "
        "stay, one idle less than RETIRE_S stays, and the work it last served goes home elsewhere",
        soon_ == [] and late_ == [m_ for m_ in (1, 2, 3, 4) if m_ != busy_][:2] and again_ == [] and busy_ in left_ and len(left_) == _Pool.KEEP and ("candles", "w-old") not in hp3._home,
        "%s %s %s %s busy %s" % (soon_, late_, again_, left_, busy_))

    def _pings(ports_):
        out_ = []
        for p_ in ports_:
            try:
                c_ = http.client.HTTPConnection("127.0.0.1", p_, timeout=10)
                c_.request("GET", "/ping")
                out_.append(c_.getresponse().status)
                c_.close()
            except OSError as e_:
                out_.append(type(e_).__name__)
        return out_

    def _until_ready(rp_):
        t0_ = time.time()
        while time.time() - t0_ < 60 and not all(m_[2] for m_ in rp_._members["candles"]):
            time.sleep(0.2)
    rp = _Pool(_real, 4)
    rp.start("candles"); rp.start("candles")
    _until_ready(rp)
    real_ports = [m[0] for m in rp._members["candles"]]
    answered = _pings(real_ports)
    chk("...members started for real: two processes of a family, each at a port the system gave, ready once they answer - none at the worker's port + its place",
        len(set(real_ports)) == 2 and all(isinstance(a_, int) and 200 <= a_ < 300 for a_ in answered) and all(m[2] for m in rp._members["candles"]), (real_ports, answered))
    rp.start("candles")
    _until_ready(rp)
    third_ = [m[0] for m in rp._members["candles"] if m[0] not in real_ports]
    stopped_ = rp.retire(time.monotonic() + _Pool.RETIRE_S + 1)
    after_ = _pings(third_ + real_ports)
    chk("...a member retired for real is gone: three of a family standing idle, the longest idle retired - its port answers nothing (the interpreter behind the launcher ended with it), the two kept answer",
        len(third_) == 1 and len(stopped_) == 1 and stopped_[0] in third_ + real_ports and after_[(third_ + real_ports).index(stopped_[0])] not in (200, 204)
        and sum(1 for a_ in after_ if a_ in (200, 204)) == 2, "third %s stopped %s pings %s" % (third_, stopped_, after_))
    for m in rp._members["candles"]:
        if m[1] is not None:
            procs.kill_tree(procs.of(m[1].pid))
    _rig_making_alone(chk, started)
    _rig_two_makings(chk)
    # EVERY ASK OF THE USER'S, AS IT WAS SERVED (2026-11-07): a worker forwarding to a child (both real servers here), the child's work 0.3 s of the
    # interpreter - two of the user's asks at once share it, one alone does not
    import paths as _pt

    pair_in = threading.Barrier(2, timeout=60)        # A AND B ARE IN THE CHILD AT ONCE BY CONSTRUCTION (2026-11-10: a loaded machine ran the two one after the other, and the rig read A beside nobody)
    x_in = threading.Event()                          # X IS IN ITS WORK AT THE CHILD when it is cancelled, by construction

    class _BusyChild(Handler):
        def _get1(self):
            if self.path.startswith("/wants"):
                self._reply(json.dumps({"cubes": {}, "files": []}).encode())
                return
            if "ticker=X&" in self.path:                  # work with a checkpoint, until its cancel reaches it (10 s at most: the rig's own bound)
                import derivations as _dvx
                x_in.set()
                t_x = time.time()
                while time.time() - t_x < 10:
                    _dvx.check()
                    time.sleep(0.01)
                self._reply(b"{}")
                return
            if "ticker=A&" in self.path or "ticker=B&" in self.path:
                pair_in.wait()
            t_end = time.thread_time() + 0.3
            while time.thread_time() < t_end:
                pass
            self._reply(b"{}")
    busy_child = _Server(("127.0.0.1", 0), partial(_BusyChild, directory=str(HERE)))
    Thread(target=busy_child.serve_forever, daemon=True).start()
    _POOL = _Pool(None, 1)
    _POOL.add("candles", busy_child.server_address[1], ready=True)
    front = _Server(("127.0.0.1", 0), partial(Handler, directory=str(HERE)))
    Thread(target=front.serve_forever, daemon=True).start()
    rec = _pt.STATE / "logs" / "asks.jsonl"
    rec.unlink(missing_ok=True)

    def page_ask(path):
        c_ = http.client.HTTPConnection("127.0.0.1", front.server_address[1], timeout=30)
        c_.request("GET", path)
        c_.getresponse().read()
        c_.close()
    try:
        pair = [Thread(target=page_ask, args=("/candles?ticker=%s&job=rec-%s" % (t_, t_),)) for t_ in ("A", "B")]
        for t_ in pair:
            t_.start()
        for t_ in pair:
            t_.join()
        t_q = time.time()
        while [a_ for a_ in list(_ASKS.values()) if not a_.get("fwd")] and time.time() - t_q < 60:   # C ALONE BY CONSTRUCTION: nothing else of this process in flight when it is asked
            time.sleep(0.05)
        page_ask("/candles?ticker=C&job=rec-C")
        order = []                                    # the worker's own thread, in order: when it stops watching the page's connection, when it relays the reply
        real_forget, real_eh = _DROPS.forget, Handler.end_headers
        _DROPS.forget = lambda w_: (order.append("forget"), real_forget(w_))[1]
        Handler.end_headers = lambda self_: (order.append("reply") if type(self_) is Handler and "ticker=D" in (getattr(self_, "path", "") or "") else None, real_eh(self_))[1]
        try:
            page_ask("/candles?ticker=D&job=rec-D")
        finally:
            del _DROPS.forget
            Handler.end_headers = real_eh
        import derivations as _dvc
        x_ask = Thread(target=page_ask, args=("/candles?ticker=X&job=rec-X",))
        x_ask.start()
        x_in.wait(30)
        _dvc.cancel_job("rec-X")                      # the user's cancel, as /cancel takes it at the child (one process here: the worker and its child share it)
        x_ask.join(30)
        import refresh as _rf
        was_port = os.environ.get("ORCHARD_SERVER_PORT")
        os.environ["ORCHARD_SERVER_PORT"] = str(front.server_address[1])
        try:
            wanted = _rf._fetch_wants()                                     # the refresh's ask of the serving program, which asks each member in turn
        finally:
            if was_port is None:
                os.environ.pop("ORCHARD_SERVER_PORT", None)
            else:
                os.environ["ORCHARD_SERVER_PORT"] = was_port
        time.sleep(0.2)
    finally:
        _POOL = was_pool
        busy_child.shutdown()
        front.shutdown()
    recorded = [json.loads(x)["path"] for x in rec.read_text(encoding="utf-8").splitlines()] if rec.exists() else []
    chk("...THE MACHINE'S OWN ASKS ARE NOT THE USER'S (2026-11-09: 2,941 of the 6,568 lines of the user's record on live were /wants): the refresh's /wants of the serving program, and the program's "
        "of each member, are the machine's where they are asked - answered, and no line of the user's",
        set(wanted) == {"cubes", "files"} and not [p_ for p_ in recorded if p_.startswith("/wants")], (wanted, recorded))
    lines = {json.loads(x)["path"].split("ticker=")[1][:1]: json.loads(x) for x in rec.read_text(encoding="utf-8").splitlines() if "ticker=" in x} if rec.exists() else {}
    lines.pop("D", None)
    x_line = lines.pop("X", None) or {}
    chk("A FORWARDED ASK'S RECORD CARRIES ITS STOP (2026-12-16: every forwarded ask's stopped_ms was None by construction, and a time until its cancel read as a whole cost): "
        "the user's ask cancelled while its work ran at the child is recorded as ended cancelled, with how long after the cancel the child's work stopped; one answered whole as not cancelled, with no stop",
        x_line.get("cancelled") is True and isinstance(x_line.get("stopped_ms"), int) and 0 <= x_line["stopped_ms"] < 5000 and (x_line.get("child") or {}).get("cancelled") is True
        and all(lines[k].get("cancelled") is False and lines[k].get("stopped_ms") is None for k in lines),
        ({k: (v.get("cancelled"), v.get("stopped_ms")) for k, v in lines.items()}, {k: x_line.get(k) for k in ("cancelled", "stopped_ms", "child", "wall")}))
    chk("...AN ASK NAMED WHOLE IN EVERY RECORD: the record's line names its ask by its route, its job, the digest of its whole path and of its work, the path for a person beside them",
        bool(x_line) and (x_line.get("route"), x_line.get("job"), x_line.get("path")) == ("/candles", "rec-X", "/candles?ticker=X&job=rec-X")
        and x_line.get("ask") == ask_named("/candles?ticker=X&job=rec-X")["ask"] and x_line.get("work") == ask_named("/candles?ticker=X&job=another")["work"],
        {k: x_line.get(k) for k in ("route", "job", "ask", "work", "path", "shortened")})
    chk("...A FORWARDED ASK IS WATCHED ONLY WHILE ITS WORK RUNS (2026-11-10: the page read a reply and closed, the worker took that for a dropped ask and cancelled the finished job at the child - "
        "the cancel ran beside the child's next ask): the worker stops watching the page's connection once the child has answered, before the reply goes to the page",
        "forget" in order and "reply" in order and order.index("forget") < order.index("reply"), order)
    named = lambda k: [p_.split("ticker=")[1][:1] for p_ in ((lines.get(k) or {}).get("child") or {}).get("beside_of", []) if "ticker=" in p_]
    got = {k: (named(k), round(from_others(v), 3), round(v["wall"], 3), (v.get("child") or {}).get("beside")) for k, v in lines.items()}
    chk("EVERY ASK OF THE USER'S, AS IT WAS SERVED (2026-11-07): a line each, with the child's own split - of two forwarded at once to one child, each names the other as "
        "beside it there, and what it waited on the other is its rest while the other ran (above nothing, within its wall); the same ask alone names no one and waited on nothing - "
        "what the record says, never how fast the machine was (the gate red on 137e255: a clock window)",
        sorted(lines) == ["A", "B", "C"] and all(lines[k].get("child") and lines[k]["child"]["pid"] == os.getpid() for k in lines)
        and named("A") == ["B"] and named("B") == ["A"] and all(0 < got[k][1] <= got[k][2] for k in ("A", "B"))
        and named("C") == [] and got["C"][3] == 0, (got, {k: ((v.get("child") or {}).get("beside_of"), v.get("beside_of")) for k, v in lines.items()}))
    import scratch
    slo_file = Path(scratch.folder(prefix="orchard-slo-")) / "slo.jsonl"
    head_ = "/indicators?ticker=X1&ind=rule%3A" + "".join(chr(97 + i % 26) for i in range(260))   # a rule's packed text, longer than the old cut (200) on its own
    one_, other_ = ask_named(head_ + "q&res=1D&job=j-1"), ask_named(head_ + "z&res=1D&job=j-1")
    job2_ = ask_named(head_ + "q&res=1D&job=j-2")
    short_ = "/candles?ticker=A&res=1D&job=rec-A"
    chk("AN ASK NAMED WHOLE IN EVERY RECORD (2026-12-16: the record cut each path at 200 characters, inside a rule's packed text, and five different asks read as one ask computed three times): "
        "two asks whose paths differ only after the 200th character have different digests and person's paths, the same route; two of the same work under two jobs share the work's digest, never the ask's",
        one_["route"] == other_["route"] == "/indicators" and one_["ask"] != other_["ask"] and one_["work"] != other_["work"] and one_["path"] != other_["path"]
        and job2_["work"] == one_["work"] and job2_["ask"] != one_["ask"] and (one_["job"], job2_["job"]) == ("j-1", "j-2"),
        {k: (one_[k], other_[k], job2_[k]) for k in ("route", "job", "ask", "work")})
    chk("...the person's path keeps every parameter in its place: a long value shortened where it stands to its head and its own digest, said in `shortened`, the parameters after it (res, job) whole; a short ask whole",
        one_["path"].startswith("/indicators?ticker=X1&ind=rule%3Aabcde") and "...#" in one_["path"] and one_["path"].endswith("&res=1D&job=j-1") and len(one_["path"]) < 100
        and one_["shortened"] == ["ind"] and ask_named(short_)["path"] == short_ and ask_named(short_)["shortened"] == [], (one_["path"], other_["path"], ask_named(short_)))
    _SLO.clear()
    _slo_note(3.5, ask_named("/backtest?slow"))
    _slo_note(0.2, ask_named("/saved"))
    _slo_note(1.5, ask_named("/backtest?quick"))
    _slo_flush(slo_file)
    early = slo_file.exists()
    _slo_flush(slo_file, time.time() + 60)
    said = [json.loads(x) for x in slo_file.read_text(encoding="utf-8").splitlines()]
    chk("THE SERVICE LEVEL OF THE USER'S ASKS: a minute is a line once it has ended - the user's asks, how many stood over the standard, the slowest and what it was, the release that served them (its commit), and the same by route",
        not early and len(said) == 1 and said[0]["asks"] == 3 and said[0]["over"] == 1 and said[0]["slowest"] == 3.5 and said[0]["path"] == "/backtest?slow" and said[0].get("code") == "5e" * 20
        and said[0].get("routes") == {"/backtest": [2, 1, 3.5], "/saved": [1, 0, 0.2]}, said)
    import derivations as _dvr

    class _Waited:
        """An ask as a request handler holds it, its work a wait with no checkpoint (the worker's wait on its child): _get and _ask_said run as they run."""
        def __init__(self, path):
            self.path, self.command, self.headers, self.asker, self._replied = path, "GET", {}, asker.OWN, False
            self._ask0, self._ask_queued, self._ask_waits, self._ask_cancelled, self._ask_stopped, self._ask_cancelled_at = (time.perf_counter(), time.thread_time()), 0.0, {}, False, None, None
            self._ask_at, self._ask_split = time.time(), None
            self._answered_by = None                                       # as parse_request leaves it: no page of another version routed

        _ask_ended = Handler._ask_ended

        def _get1(self):
            t_end = time.perf_counter() + 0.6
            while time.perf_counter() < t_end:
                time.sleep(0.01)
            self._reply(b"{}")

        def _reply(self, body, code=200, **kw):
            self._replied = True

    def _asked(path, cancel_after=None):
        h, cancelled_at = _Waited(path), []
        if cancel_after is not None:
            Thread(target=lambda: (time.sleep(cancel_after), cancelled_at.append(time.time()), _dvr.cancel_job("waited-cancelled")), daemon=True).start()
        Handler._get(h)
        work = time.perf_counter() - h._ask0[0]
        Handler._ask_said(h)
        return (cancelled_at[0] - h._ask_at) if cancelled_at else None, work
    _SLO.clear()
    to_cancel, work_c = _asked("/derive?name=marketcap&job=waited-cancelled", cancel_after=0.1)
    cancelled = max((r[4].get("/derive") or [0, 0, 0.0])[2] for r in _SLO.values())
    _SLO.clear()
    _never, work_w = _asked("/derive?name=marketcap&job=waited-whole")
    whole = max((r[4].get("/derive") or [0, 0, 0.0])[2] for r in _SLO.values())
    _SLO.clear()
    chk("THE USER'S WAIT ENDS AT THE CANCEL (2026-11-07: three boot asks the page cancelled a second in were counted 5.6 s, and raised the alert): an ask whose work ran on past "
        "its cancel is counted from its start to the cancel's arrival, short of its work; one never cancelled for all of its work - what the record says, never how fast the machine was",
        abs(cancelled - to_cancel) <= 0.01 and cancelled < work_c and abs(whole - work_w) <= 0.01, (cancelled, to_cancel, work_c, whole, work_w))
    _SLO.clear()
    _slo_note(_counted_wait(240.0, {"the engine's run being made": 238.0}), ask_named("/backtest?made"))
    _slo_note(_counted_wait(240.0, {"a run another ask is making": 100.0, "a book another ask is making": 138.0}), ask_named("/backtest?two"))
    _slo_note(_counted_wait(243.0, {"the engine's run being made": 238.0}), ask_named("/backtest?five"))
    _slo_note(_counted_wait(240.0, {"a turn among the strategies being made": 180.0, "the engine's run being made": 58.0}), ask_named("/backtest?turn"))
    _slo_note(_counted_wait(4.0, {"the names' live tails": 3.9}), ask_named("/chart"))
    by_route = dict(list(_SLO.values())[0][4])
    _SLO.clear()
    chk("A RUN BEING MADE IS NOT THE USER'S WAIT (an ask that is the first to need a run waits its making; the page says so at the pane): an ask of 240 s of which 238 s are the run being made is not over, "
        "nor is one split between a run and a book another ask makes, nor one that waited its turn among the strategies being made ('waiting for N strategies being made before it') and then its making; "
        "5 s of anything else is (243 s with 238 s of the making; 4 s of another wait)",
        by_route == {"/backtest": [4, 1, 5.0], "/chart": [1, 1, 4.0]}, by_route)
    chk("EVERY REPLY NAMES THE CODE THAT MADE IT: a forwarded one the child's, and how many runs the child made whole; the next on the same connection this process's own, a static file's too, naming its commit",
        forwarded.getheader("X-Orchard-Code") == "the child's code" and forwarded.getheader("X-Orchard-Made") == "7"
        and own.getheader("X-Orchard-Code") == _CODE_NAME and filed.getheader("X-Orchard-Code") == _CODE_NAME and _CODE_NAME.startswith("5e" * 20 + " "), (forwarded.getheader("X-Orchard-Code"), own.getheader("X-Orchard-Code")))
    chk("the listen queue: 40 new connections at once while the process is busy - none refused, every one answered (the default 5 refused 109 of 200)",
        not refused and len(done) == 40 and all(d.startswith(b"HTTP/1.1 204") for d in done), str((len(refused), len(done), done[:1])))
    # AN ASK PAST THE STANDARD SAYS WHERE IT STANDS (2026-11-10: the sector colour of 14.9 s ended before the first look at 15 s)
    held_ = threading.Event()

    def _deep_in_its_work():
        held_.wait(30)
    th_ = Thread(target=_deep_in_its_work, daemon=True)
    th_.start()
    time.sleep(0.05)
    _ASKS[th_.ident] = dict(ask_named("/rig?stands"), at=time.time() - (ASK_STANDARD_S + 0.1))
    told_ = {}
    try:
        first_ = [l_ for l_ in _where_asks_stand(told_, sys._current_frames(), time.time()) if "/rig?stands" in l_]
        again_ = [l_ for l_ in _where_asks_stand(told_, sys._current_frames(), time.time()) if "/rig?stands" in l_]
        later_ = [l_ for l_ in _where_asks_stand(told_, sys._current_frames(), time.time() + ASK_STANDARD_S + 0.2) if "/rig?stands" in l_]
        _ASKS[th_.ident] = dict(ask_named("/rig?next"), at=time.time() - (ASK_STANDARD_S + 0.1))   # the next ask on the same thread, begun and past the standard between two looks
        next_ = [l_ for l_ in _where_asks_stand(told_, sys._current_frames(), time.time()) if "/rig?next" in l_]
    finally:
        _ASKS.pop(th_.ident, None)
        held_.set()
    chk("AN ASK PAST THE STANDARD SAYS WHERE IT STANDS: just past the standard, one line naming the function it is in; at the next look none; past twice its age, one more",
        len(first_) == 1 and "_deep_in_its_work" in first_[0] and not again_ and len(later_) == 1, (first_, again_, later_))
    chk("...the next ask on the same thread says from its own standard, never at the age the one before it had reached", len(next_) == 1, next_)
    import subprocess as _sp
    import scratch
    import candles as _candles
    _cal, _size = XT.Calendar.xnys(), XT.size_named(1, "day")
    _sl = XT.slots(_cal, XT.et("2024-01-02", "00:00"), XT.et("2024-03-15", "00:00"), _size, _candles.SESSION)[:40]
    _slots = Path(scratch.folder(prefix="orchard-cold-")) / "slots.json"
    _slots.write_text(json.dumps([[int(a_), int(b_)] for a_, b_ in _sl]), encoding="utf-8")
    got = _sp.run([sys.executable, "-c", "import sys; sys.path[:0] = [%r, %r]; import serve; serve._cold_cancel_rig(%r)" % (str(HERE), str(HERE.parent / "library"), str(_slots))],
                  capture_output=True, text=True, timeout=600, env=dict(os.environ, ORCHARD_LOCAL=str(_slots.parent)))
    said = json.loads((got.stdout.strip().splitlines() or ["{}"])[-1] or "{}")
    chk("A CANCEL STOPS THE WORK IN A COLD PROCESS (2026-11-07: a new release's child took the page's three boot asks at once, each built the exchange's calendar, and their cancels "
        "waited 5.6 s): a fresh serving process, warmed as it starts, then three derives through the route at once as its first asks - the exchange's calendar built once, by the "
        "start, never by an ask; the two cancelled 0.1 s in stop before their work is done; the third, never cancelled, answers - what happened, never how fast (2026-11-10: "
        "a clock window of 0.5 s read a loaded machine's 1.233 s as a defect)",
        bool(said.get("cancelled")) and all(x["stopped"] for x in said["cancelled"]) and said.get("third_answered") is True
        and said.get("calendar_by_start") == 1 and said.get("calendar_by_asks") == 0, (said, got.stderr[-400:]))
    print("  the cold rig measured: %s" % json.dumps(said))
    _one_saved_work_rig(chk)
    print("RESULT:", "ALL PASS" if ok else "FAILURES")
    return ok


def _one_saved_work_rig(chk):
    """THE SAVED WORK IS ONE ON THE MACHINE (2026-11-10: a verify instance worked on its own copy of it, taken afresh at each start, so a
    restart put live's list back over whatever it had saved): two real servers on one machine's data - live's and a verify instance (--verify) - each saving
    strategies, mixes and watched names at the same moments; then the verify instance restarted."""
    import shutil as _sho
    import subprocess as _spo
    import scratch
    import urllib.request as _uro
    import urllib.error as _ure
    one = Path(scratch.folder(prefix="orchard-one-"))
    local = one / "machine" / "x" / ".local"                 # the machine's data root: the saved work beside it (paths.MACHINE_DATA)
    data_home = one / "machine" / "OrchardData"
    (data_home / "books_2").mkdir(parents=True)
    local.mkdir(parents=True)
    import rules as _RLo
    base_rule = {"buy": [{"exec": "next_open", "while": [{"src": "rsi:2~s/1D", "what": "below", "obj": {"num": 5}}]}], "sell": [{"exec": "next_open", "while": [{"src": "rsi:2~s/1D", "what": "above", "obj": {"num": 70}}]}]}
    base_recipe = {"rule": base_rule, "spec": _RLo.encode(base_rule)}                 # a saved strategy is its rule and its spec
    fileio.write_json(data_home / "saved_strategies_5.json", {"base": base_recipe})
    procs_, ports = {}, []
    for _ in range(2):
        s_ = socket.socket()
        s_.bind(("127.0.0.1", 0))
        ports.append(s_.getsockname()[1])
        s_.close()
    live_port, verify_port = ports
    base_env = {k: v for k, v in os.environ.items() if not k.startswith("ORCHARD_")}

    import rig_release

    def up(name, port, more, env_more):
        log = open(one / ("%s.log" % name), "ab")
        procs_[name] = _spo.Popen(rig_release.as_it_is(port, "--worker", "--compute-off", *more), cwd=str(HERE),
                                  env=dict(base_env, ORCHARD_LOCAL=str(local), **env_more), stdout=log, stderr=_spo.STDOUT)
        t0 = time.time()
        while time.time() - t0 < 90:
            try:
                _uro.urlopen("http://127.0.0.1:%d/ping" % port, timeout=2).read()
                return
            except OSError:
                time.sleep(0.2)
        raise RuntimeError("the %s server did not answer: %s" % (name, (one / ("%s.log" % name)).read_text(encoding="utf-8", errors="replace")[-400:]))

    def ask(port, path, body=None):
        req = _uro.Request("http://127.0.0.1:%d%s" % (port, path), data=None if body is None else json.dumps(body).encode("utf-8"), method="GET" if body is None else "POST")
        with _uro.urlopen(req, timeout=60) as r:
            return json.loads(r.read().decode("utf-8"))

    def lists(port):
        return set(ask(port, "/saved")["strategies"]), set(ask(port, "/mixes")["mixes"]), set(ask(port, "/watchlist")["names"])

    def saver(port, who):
        for k in range(6):
            ask(port, "/saved?do=save&name=%s%d" % (who, k), base_recipe)
            ask(port, "/mixes?do=save&name=%s%d" % (who, k), {"sleeves": [{"name": "base", "allocation": 1}], "reset": "never", "borrowing": 0})
            ask(port, "/watchlist?add=%s%d" % (who.upper(), k), {})
    try:
        up("live", live_port, [], {})
        up("verify", verify_port, ["--verify"], {"ORCHARD_STATE": str(one / "verifystate")})
        with _uro.urlopen("http://127.0.0.1:%d/saved" % live_port, timeout=60) as r_:
            named_ = r_.headers.get("X-Orchard-Code") or ""
        chk("A SERVER IS BORN NAMING ITS RELEASE: a real one's reply names the commit of the checkout it runs from, as the process facts say it", named_.startswith(rig_release.COMMIT + " "), named_)
        hand = "sma:20(dollars)~s/1D"                                                   # a formula built by hand that is the average dollar volume's own definition (the shipped line sma:{n}(dollars))
        hand_rule = {"buy": [{"exec": "next_open", "while": [{"src": hand, "what": "above", "obj": {"num": 0}}]}], "sell": [{"exec": "next_open", "while": [{"src": hand, "what": "below", "obj": {"num": 0}}]}]}
        seam = {"rule": {"buy": [{"when": None, "exec": "next_open", "while": [{"src": hand, "chipSpec": hand, "what": "above", "obj": {"num": 0}}]}], "sell": []}, "spec": _RLo.encode(hand_rule),
                "indicators": [{"spec": hand, "def": {"key": "sma", "period": 20, "of": "dollars", "sres": "1D"}}]}
        store = data_home / "saved_strategies_5.json"
        said_save = ask(live_port, "/saved?do=save&name=seam", seam)["strategies"]
        at_save = fileio.read_json(store)
        listed = [ask(port_, "/saved")["strategies"] for port_ in (live_port, verify_port)]
        said_del = ask(live_port, "/saved?do=delete&name=seam", {})["strategies"]
        texts_ = lambda all_: (lambda r_: (r_["indicators"][0]["spec"], r_["rule"]["buy"][0]["while"][0]["src"], r_["rule"]["buy"][0]["while"][0]["chipSpec"]) if r_ else None)(all_.get("seam"))   # its indicator, its row's line, its chip's
        at_del = fileio.read_json(store)
        chk("A SAVED STRATEGY IS SERVED AS THE STORE HOLDS IT (the seam, 2026-12-11): through the real handlers of live and of a verify instance, the reply to a save, the list on each and the reply to a delete are "
            "the store file's own content - a formula built by hand that is a saved line's definition comes back as the formula in its indicator, its row's line and its chip's, never respelled as the line's name",
            said_save == at_save == listed[0] == listed[1] and said_del == at_del and "seam" not in said_del
            and all(texts_(x) == (hand,) * 3 for x in [said_save] + listed),
            {"replied": said_save.get("seam"), "stored": at_save.get("seam"), "listed": [x.get("seam") for x in listed]})
        import watchlist as _wlr
        try:
            _wlr.add("@@@", path=one / "refused_watchlist.txt")
            writer_ = None
        except ValueError as ex_:
            writer_ = str(ex_)                                                          # the writer's own words for a name it refuses
        try:
            ask(live_port, "/watchlist?add=%40%40%40", {})
            route_ = None
        except _ure.HTTPError as refusal_:
            route_ = (refusal_.code, json.loads(refusal_.read().decode("utf-8")))
        chk("A REFUSED WATCHED NAME IS REFUSED IN THE WRITER'S OWN WORDS: the /watchlist POST of a name watchlist.add refuses answers 400 with that refusal's message untouched - never a phrase of the route's own",
            writer_ is not None and route_ == (400, {"error": writer_}), {"writer": writer_, "route": route_})
        ths = [threading.Thread(target=saver, args=(live_port, "live")), threading.Thread(target=saver, args=(verify_port, "verify"))]
        for th in ths:
            th.start()
        for th in ths:
            th.join(120)
        want_s = {"base"} | {"%s%d" % (w, k) for w in ("live", "verify") for k in range(6)}
        want_m = {"%s%d" % (w, k) for w in ("live", "verify") for k in range(6)}
        want_w = {"%s%d" % (w, k) for w in ("LIVE", "VERIFY") for k in range(6)}
        on_live, on_verify = lists(live_port), lists(verify_port)
        chk("THE SAVED WORK IS ONE ON THE MACHINE (2026-11-10): live and a verify instance each saving strategies, mixes and watched names at the "
            "same moments - each one's saves are on the other's lists at its next read, and none is lost", on_live == on_verify == (want_s, want_m, want_w),
            ([sorted(x ^ y) for x, y in zip(on_live, (want_s, want_m, want_w))], [sorted(x ^ y) for x, y in zip(on_verify, (want_s, want_m, want_w))]))
        procs.kill_tree(procs.of(procs_["verify"].pid))
        procs_["verify"].wait(30)
        up("verify", verify_port, ["--verify"], {"ORCHARD_STATE": str(one / "verifystate")})
        chk("...A VERIFY INSTANCE'S RESTART KEEPS WHAT IT SAVED: no copy is taken over it", lists(verify_port) == (want_s, want_m, want_w), lists(verify_port))
        books = {}
        for name, more, env_more in (("live", [], {}), ("verify", ["--verify"], {"ORCHARD_STATE": str(one / "verifystate")})):
            got = _spo.run([sys.executable, "-c", "import sys; sys.argv = ['serve.py'] + %r; sys.path.insert(0, %r); import serve, paths; print(paths.BOOKS)" % (more, str(HERE))],
                           capture_output=True, text=True, timeout=120, cwd=str(HERE), env=dict(base_env, ORCHARD_LOCAL=str(local), **env_more))
            books[name] = Path(got.stdout.strip().splitlines()[-1]) if got.stdout.strip() else got.stderr[-300:]
        chk("...AND ITS BOOKS ARE ITS OWN: live reads the books' definitions, a verify instance its state's (the books run on live alone)",
            books["live"] == (data_home / "books_2").resolve() and books["verify"] == (one / "verifystate" / "books_defs").resolve(), books)
        _who_made_seam(chk, live_port, verify_port, data_home, base_recipe)
    finally:
        for p_ in procs_.values():
            if p_.poll() is None:
                procs.kill_tree(procs.of(p_.pid))
                p_.wait(30)
        _sho.rmtree(one, ignore_errors=True)


def _who_made_seam(chk, live_port, verify_port, data_home, recipe):
    """WHO MADE A SAVED STRATEGY, through the real handlers of live and a verify instance on one machine's data: whose ask a save is comes from the ask's
    own mark (X-Orchard-Machine), the file it lands in from that, and /saved says who made each entry."""
    import urllib.error as _ue
    import urllib.request as _uro
    user_store, machine_store = data_home / "saved_strategies_5.json", data_home / "saved_strategies_5_machine.json"

    def ask(port, path, body=None, machine=False):
        req = _uro.Request("http://127.0.0.1:%d%s" % (port, path), data=None if body is None else json.dumps(body).encode("utf-8"), method="GET" if body is None else "POST",
                           headers={"X-Orchard-Machine": "1"} if machine else {})
        try:
            with _uro.urlopen(req, timeout=60) as r:
                return r.status, json.loads(r.read().decode("utf-8"))
        except _ue.HTTPError as e:
            return e.code, json.loads(e.read().decode("utf-8"))
    bytes_of = lambda p_: p_.read_bytes() if p_.exists() else None
    held = lambda p_: fileio.read_json(p_) if p_.exists() else {}
    user_bytes = user_store.read_bytes()
    c1, said1 = ask(live_port, "/saved?do=save&name=its%20own", recipe, machine=True)
    c2, said2 = ask(verify_port, "/saved?do=save&name=its%20booked", recipe, machine=True)
    listed = [ask(p_, "/saved")[1] for p_ in (live_port, verify_port)]
    chk("WHO MADE A SAVED STRATEGY (the seam): a save the machine's ask made, on live and on a verify instance, lands in the machine's file beside the user's and the user's file's bytes do not move; "
        "the reply and /saved on each serve both files as they are held, and say the machine's names",
        c1 == c2 == 200 and user_store.read_bytes() == user_bytes and sorted(held(machine_store)) == ["its booked", "its own"]
        and all(x["strategies"] == dict(fileio.read_json(user_store), **held(machine_store)) and list(x["strategies"]) == sorted(x["strategies"], key=str.casefold)
                and x.get("machine") == ["its booked", "its own"] for x in listed + [said2]) and said1.get("machine") == ["its own"],
        {"codes": (c1, c2), "machine": [x.get("machine") for x in listed]})
    machine_bytes = bytes_of(machine_store)
    r_save, r_del = ask(live_port, "/saved?do=save&name=base", recipe, machine=True), ask(live_port, "/saved?do=delete&name=base", {}, machine=True)
    r_user = ask(live_port, "/saved?do=save&name=its%20own", recipe)
    chk("...the machine's ask saving or deleting a name the user holds is refused in words, and the user's ask saving under the machine's name is refused in words that say whose it is; neither file moves",
        r_save[0] == r_del[0] == r_user[0] == 400 and "the user's saved strategy" in r_save[1].get("error", "") and "the user's saved strategy" in r_del[1].get("error", "")
        and "the machine's saved strategy" in r_user[1].get("error", "") and "another name" in r_user[1].get("error", "") and user_store.read_bytes() == user_bytes and bytes_of(machine_store) == machine_bytes,
        [r_save, r_del, r_user])
    (data_home / "books_2" / "b.json").write_text(json.dumps({"name": "b", "rule": "saved:its booked"}), encoding="utf-8")
    c_mix, _m = ask(live_port, "/mixes?do=save&name=own%20mix", {"sleeves": [{"name": "its own", "allocation": 1}], "reset": "never", "borrowing": 0})
    r_book, r_mix = ask(live_port, "/saved?do=save&name=its%20booked", recipe, machine=True), ask(live_port, "/saved?do=save&name=its%20own", recipe, machine=True)
    chk("...the machine's replace of its own entry that a book or a mix names is refused, by the holder's name, and its file does not move",
        c_mix == 200 and r_book[0] == r_mix[0] == 400 and "the book 'b'" in r_book[1].get("error", "") and "the mix 'own mix'" in r_mix[1].get("error", "") and bytes_of(machine_store) == machine_bytes, [c_mix, r_book, r_mix])
    ask(live_port, "/mixes?do=delete&name=own%20mix", {})
    c_del, said_del = ask(verify_port, "/saved?do=delete&name=its%20own", {})
    chk("...the user's ask deletes the machine's entry: gone from its file and from the reply, the user's file's bytes unchanged",
        c_del == 200 and "its own" not in held(machine_store) and "its own" not in said_del["strategies"] and said_del.get("machine") == ["its booked"] and user_store.read_bytes() == user_bytes, (c_del, said_del.get("machine")))


def _cold_cancel_rig(slots_file):
    """The cancel rig's own process (_selftest runs it fresh, nothing of a calendar or a world in it - its slots made by the parent): a hand
    world of 20,000 names, the serving process's start warm, then the page's boot asks through the real route as the process's first asks.
    Prints {cancelled: [{stopped, after_cancel_s}], beside_s, alone_s} as its last line."""
    import threading
    import urllib.parse as up
    import numpy as np
    import dataset_query as dq
    import derivations as dv
    import world as _wd
    sl = json.loads(Path(slots_file).read_text(encoding="utf-8"))
    st, en = np.array([a_ for a_, _b in sl], dtype=np.int64), np.array([b_ for _a, b_ in sl], dtype=np.int64)
    size = XT.size_named(1, "day")
    names = ["N%05d" % k for k in range(20000)] + ["SPY"]
    px = 100 * np.cumprod(1 + np.random.default_rng(7).normal(0, 0.01, (len(names), len(st))), axis=1)
    member = np.ones(px.shape, dtype=bool)
    mk = _wd.hand(names, st, en, {"o": px, "h": px, "l": px, "c": px, "vw": px, "v": np.full(px.shape, 1e6)}, member, size)
    recs = [{"t": t, "row": k, "shares": 1e8} for k, t in enumerate(names)]
    ds = {"matrix": {"starts": st, "ends": en, "size": size}, "mtime": "the cold rig", "recs": recs, "by_t": {m["t"]: m for m in recs}}
    dq._load = lambda: ds
    _wd.matrix = lambda ds_, kind, floor, size_, a, b, parts, ids=None, flow=False: mk(ds_, kind, floor, size_, a, b, parts, ids)
    _wd.members_of = lambda ds_, kind, floor: member
    import exchange_calendars as _xc
    _real_gc, built = _xc.get_calendar, []
    _xc.get_calendar = lambda *a, **k: (built.append(1), _real_gc(*a, **k))[1]   # the exchange's calendar, counted where it is built
    _warm_world()                                   # the serving process's start, as _serve_compute runs it (in its own thread there, long before the page asks)
    by_start, built[:] = len(built), []

    class _Ask:
        def __init__(self, path):
            self.path, self.headers, self._replied = path, {}, False

        def _reply(self, body, code=200, **kw):
            self._replied = True

    b_ms = int(en[-1]) // 1_000_000
    ask = lambda win, job: "/derive?name=return&set=sp500&b=%d&win=-%d&res=1D&job=%s" % (b_ms, win, job)
    out = {}

    def run(path):
        job = up.parse_qs(up.urlparse(path).query)["job"][0]
        dv.bind(job)
        try:
            dv.check()
            Handler._get1(_Ask(path))
            out[job] = (False, time.perf_counter())
        except dv.JobCancelled:
            out[job] = (True, time.perf_counter())
        finally:
            dv.bind(None)
    ths = [threading.Thread(target=run, args=(p,)) for p in (ask(21, "c-1"), ask(20, "c-2"), ask(19, "beside"))]
    t0 = time.perf_counter()
    for t in ths:
        t.start()
    time.sleep(0.1)
    cancelled_at = time.perf_counter()
    dv.cancel_job("c-1")
    dv.cancel_job("c-2")
    for t in ths:
        t.join()
    beside = out["beside"][1] - t0
    by_asks = len(built)
    dv._cache.clear()
    t1 = time.perf_counter()
    run(ask(19, "alone"))
    print(json.dumps({"cancelled": [{"stopped": out[j][0], "after_cancel_s": round(out[j][1] - cancelled_at, 3)} for j in ("c-1", "c-2")], "third_answered": not out["beside"][0],
                      "calendar_by_start": by_start, "calendar_by_asks": by_asks, "beside_s": round(beside, 3), "alone_s": round(out["alone"][1] - t1, 3)}))


_SERVING = {"[port]": int, "--verify": None, "--compute-off": None, "--front": int, "--watchdog": None}
MODES = {                                             # THE SERVER RUNS ONLY WHEN ASKED TO: every word it knows; a word it does not know, or none, is refused, named, nothing started
    "--selftest": {},
    "--compute": {"<port>": int},                     # a compute child, spawned by its worker on the port the system gave
    "--worker": _SERVING,                             # the server itself, plus the reload-watch and orphan-guard threads (the supervisor's, a landing's, a suite's start)
    "--no-reload": dict(_SERVING, **{"--open": None}),    # a plain single process, no auto-reload (a suite's server, a debug run)
    "--reload": dict(_SERVING, **{"--open": None}),       # a pid-STABLE parent that owns a worker child and starts it again on a code change (a preview tool tracks THIS pid)
}


def main():
    global PORT
    mode, opt = _modes.asked(sys.argv[1:], MODES, "app/serve.py")
    if mode == "--selftest":
        sys.exit(0 if _selftest() else 1)
    _name_release(procs.head(HERE.parent))
    PORT = opt["port"] if "port" in opt else int(os.environ.get("PORT") or 8765)   # the table's port (0: the system gives one; a --front's value is its own, never the port), else the PORT environment, else 8765
    if mode == "--compute":
        _serve_compute(PORT)
        return
    if mode != "--worker" and _adopt_running(opt):   # a LAUNCH (--reload or --no-reload), never a spawned worker: one server per repo, adopted if it is already up
        return
    if mode == "--reload":
        _supervise(opt)
        return
    _serve(mode, opt)


class _Server(http.server.ThreadingHTTPServer):
    # THE LISTEN QUEUE AT THE SYSTEM'S MAXIMUM (2026-10-03, the gate's intermittent "Failed to fetch"): Python's default is 5. While the
    # process is busy (a 64-second backtest holding the interpreter) a burst of the browser's new connections overflowed it, and Windows
    # REFUSES a connection beyond the queue at once - the browser said "Failed to fetch" in 39 ms, the server never saw the request
    # (the wire log). Measured: 109 of 200 new connections refused at 5, none at 128.
    request_queue_size = socket.SOMAXCONN
    listener = asker.PLAIN                             # who a request through it is: this computer, which alone passes the door; its own servers' hops say for whom they ask

    def __init__(self, *a, **k):
        self.conns = {}                                # connection -> the moment it was accepted (monotonic) while its first ask is on its way, True an ask in flight, False kept idle (Handler): what a server leaving the port closes, and what it waits for
        super().__init__(*a, **k)

    def process_request(self, request, client_address):
        self.conns[request] = time.monotonic()         # accepted, its first ask on its way: the wait for it is counted from here
        super().process_request(request, client_address)

    def shutdown_request(self, request):
        self.conns.pop(request, None)
        super().shutdown_request(request)

    def handle_error(self, request, client_address):
        # The belt behind do_GET/do_POST's guard: the browser's connection failing outside a
        # handler (the keep-alive read of the next request, the final flush) is the browser
        # gone, never a server fault - swallow exactly that; everything else stays loud.
        if isinstance(sys.exc_info()[1], _ClientGone) or _LEAVING.is_set():
            return
        super().handle_error(request, client_address)


class _SignInServer(_Server):
    """THE LISTENER ANOTHER DEVICE SIGNS IN AT: https, on every network this computer is on, heard by a private address alone (sign_in.is_peer, before a
    byte is read or written). Who a request through it is: a signed-in device where its session stands, a stranger everywhere else - never this
    computer, whatever it says, this computer's own browser included. ONE THAT SAYS NOTHING HOLDS NOTHING: accepting does no more than accept, the
    handshake is made in the connection's own thread within HANDSHAKE_S, one who has not signed in is heard for UNKNOWN_S on a connection, and no more
    than UNKNOWN_MOST such connections stand at a time."""
    listener = asker.Listener(asker.SIGNED_IN, False, "https", sign_in.is_peer, sign_in.signed)

    def __init__(self, *a, **k):
        self.unknown = {}                              # connection -> when it was accepted (monotonic), until a request on it is a signed-in device's
        self.context, self.certificate = sign_in.context(), sign_in.certificate_made()
        super().__init__(*a, **k)

    def get_request(self):
        request, address = super().get_request()
        try:
            return self.context.wrap_socket(request, server_side=True, do_handshake_on_connect=False), address
        except (OSError, ValueError) as ex:            # gone already: no connection to answer
            request.close()
            raise OSError("no connection") from ex

    def verify_request(self, request, client_address):
        if not sign_in.is_peer(client_address[0]):
            say, unsaid = asker.said_once(client_address[0], "network")
            if say:
                _wire("closed a connection from %s before it was read: not an address of a private network%s" % (client_address[0], " (%d more since its last line)" % unsaid if unsaid else ""))
            return False
        return len(self.unknown) < UNKNOWN_MOST

    def process_request(self, request, client_address):
        self.unknown[request] = time.monotonic()
        super().process_request(request, client_address)

    def finish_request(self, request, client_address):
        request.settimeout(HANDSHAKE_S)
        try:
            request.do_handshake()
        except (OSError, ValueError):                  # no TLS, a certificate not taken, silence: nobody is there to answer
            return
        request.settimeout(UNKNOWN_S)
        super().finish_request(request, client_address)

    def shutdown_request(self, request):
        self.unknown.pop(request, None)
        super().shutdown_request(request)

    def known(self, request):
        """A request on this connection is a signed-in device's: it is kept as one."""
        if self.unknown.pop(request, None) is not None:
            request.settimeout(QUIET_S)

    def turn(self):
        """What is due now: the connections of those who did not sign in in their time cut (one that says nothing at all ends by its own
        silence; the cut ends one that goes on saying a little), and a certificate made anew taken up."""
        for request, at in list(self.unknown.items()):
            if time.monotonic() - at >= UNKNOWN_S:
                _cut(request)
        if self.certificate != sign_in.certificate_made():
            self.context, self.certificate = sign_in.context(), sign_in.certificate_made()


def _cut(conn):
    """A connection ended from outside its own thread: the socket itself, TLS or not (TLS's own ending would take the thread's reading from under it)."""
    try:
        socket.socket.shutdown(conn, socket.SHUT_RDWR)
    except OSError:
        pass


HANDSHAKE_S, QUIET_S = 10.0, 300.0             # how long a connection's handshake may take; how long a signed-in device's connection that says nothing is kept
UNKNOWN_S, UNKNOWN_MOST = 60.0, 64             # how long one who has not signed in is heard on a connection; how many such connections stand at a time
BODY_STRANGER, BODY_SIGNED = 4096, 1 << 20     # the longest body read through a listener another device reaches: a password, from one who has not signed in; a saved strategy's recipe, from any other asker
SIGN_IN_TURN_S = 1.0                           # how soon the listener follows the password: open once one is set, shut once none is
SIGN_IN_PAGE = """<!DOCTYPE html>
<html lang=en><meta charset=utf-8><meta name=viewport content="width=device-width,initial-scale=1"><title>Orchard</title>
<style>:root{color-scheme:light dark}body{font:16px system-ui,sans-serif;display:grid;place-items:center;min-height:100vh;margin:0}form{display:grid;gap:12px;width:min(280px,86vw)}
h1{font-size:22px;font-weight:600;margin:0}input,button{font:inherit;padding:9px 11px;border-radius:6px;border:1px solid #8888}button{cursor:pointer}p{margin:0}</style>
<form method=post action=/sign-in><h1>Orchard</h1><!--said--><input type=password name=password aria-label=Password placeholder=Password autocomplete=current-password required autofocus><button>Sign in</button></form></html>
"""
# THIS PROCESS'S LISTENERS ON THE PORTS PEOPLE OPEN, while it holds them: "server" the user's own, "sign-in" the one another device signs in at - held only
# by the process that holds the user's port, and only while a password stands. They are opened, shared, taken and left together.
_FRONT = {}
_SIGN_IN_LOCK = Lock()                         # one opening, taking or shutting of the sign-in's listener at a time
_LEAVING = threading.Event()                   # this server has handed the port over
_OWN = {}                                      # "server": this process's listener on its own port
DRAIN_S = 600                                  # how long a server that has left the port waits for the asks in flight: a page's cancel ends its ask at once, so this bounds only what nobody cancels
FRESH_S = 5.0                                  # how long a server that has left the port waits for the first ask on a connection, from that connection's own accept: closing one is a refusal the browser does not ask again, one kept idle it does


def _counted_wait(waited, waits):
    """WHAT THE USER WAITED THAT THE STANDARD JUDGES: an ask's seconds less those it spent in the making of a run it needs (MAKING_WAITS, named in its [ask] line
    and said at its pane): a run is made once, by the ask that first needs it, and what that ask waits is the making's own time. The rest of the ask is counted."""
    return max(0.0, waited - sum(waits.get(n, 0.0) for n in MAKING_WAITS))


def _slo_note(wall, named, code=None):
    """One ask of the user's into its minute: `named` the ask as ask_named names it (the slowest's path is its person's path, the same as in logs/asks.jsonl)."""
    m = int(time.time() // 60)
    over = wall > ASK_STANDARD_S
    with _SLO_LOCK:
        r = _SLO.setdefault((m, code or _CODE_COMMIT), [0, 0, 0.0, "", {}])   # each minute's line names the release that answered (a page of another version's asks are that release's)
        r[0] += 1
        r[1] += over
        if wall > r[2]:
            r[2], r[3] = wall, named["path"]
        by = r[4].setdefault(named["route"], [0, 0, 0.0])   # its route: the path without its query
        by[0] += 1
        by[1] += over
        by[2] = max(by[2], wall)


RING_TURN_S = 60.0                             # s between two turns of the rings this server keeps: a ring holds at most its length and this much more


def _ring_turn():
    """THE RINGS THIS SERVER KEEPS TURN ON ITS CLOCK (library/ring.py turn, video_turn), whether anyone posts or not: its own state's frames always;
    the machine's video ring while it holds the front port, as the server the recorder posts to - a server beside it (a release not yet
    answering, a proving instance) turns no ring of another's."""
    import ring as _ring
    _ring.turn()
    if _FRONT.get("server") is not None:
        _ring.video_turn()


def _ring_turns():
    """The rings' turn every RING_TURN_S; one that fails is said in the log and turned again at the next."""
    while True:
        time.sleep(RING_TURN_S)
        try:
            _ring_turn()
        except Exception as ex:
            print("the rings' turn failed: %s: %s" % (type(ex).__name__, str(ex)[:200]), flush=True)


def _slo_writer():
    """THE SERVICE LEVEL OF THE USER'S ASKS (2026-11-06, standard practice: a service level read from what was served): each minute anything was asked, how many asks, how many over the standard, the slowest -
    a line of logs/slo.jsonl, naming the release that served them (its commit: the supervisor judges the release answering on its own minutes) and the same by route (the path without its
    query: an alert held across a landing ends when the release answering serves its route within the standard). Every ask the page makes but its ticks; never the machine's own (a warm's, a
    probe's, a child's ask for a book: X-Orchard-Machine). Each ask is counted for what the user waited (2026-11-07): one the page cancelled, up to its cancel, and less the seconds it spent in the making of a run it needed (_counted_wait)."""
    import paths as _pt
    while True:
        time.sleep(20)
        _slo_flush(_pt.STATE / "logs" / "slo.jsonl")


def _slo_flush(path, now=None):
    """Every minute that has ended, a line."""
    now = int((time.time() if now is None else now) // 60)
    with _SLO_LOCK:
        done = [(k, _SLO.pop(k)) for k in sorted(_SLO) if k[0] < now]
    for (m, code), r in done:
        try:
            fileio.append_line(path, json.dumps({"minute": m * 60, "pid": os.getpid(), "code": code, "asks": r[0], "over": r[1], "slowest": round(r[2], 2), "path": r[3],
                                                 "routes": {k: [a, o, round(s, 2)] for k, (a, o, s) in sorted(r[4].items())}}))
        except OSError:
            pass


def _front_open(port, shared=None):
    """THE FRONT PORT, THE ONE PEOPLE OPEN, AT THE ADDRESS THE MACHINE ANSWERS ON (settings APP_ADDRESS): bound here, or taken from the version holding it (socket.share, so
    there is no moment with nobody listening and nothing to hop through). A SHARED SOCKET KEEPS THE ADDRESS IT WAS BOUND AT, so it is taken only
    when that address is the setting's; one bound at another is closed here, and the port is bound anew at the setting's once the version holding it has
    let it go (its leave, which the landing asks next) - so the setting and the open door cannot disagree until a restart. That one case has a
    moment with nobody answering on the port, said in the log. -> True when the port is held from this moment, False when it is bound anew later."""
    listen = settings.get("APP_ADDRESS")
    if shared is not None:
        got = socket.fromshare(shared)
        if got.getsockname()[0] != listen:
            got.close()
            print("the front port was handed over at another address than the one Orchard answers on (APP_ADDRESS): it is bound anew once the version holding it lets it go", flush=True)
            Thread(target=_front_anew, args=(port,), name="the front port, bound anew", daemon=True).start()
            return False
    srv = _Server((listen, port), partial(Handler, directory=str(HERE)), bind_and_activate=shared is None)
    if shared is not None:
        srv.socket.close()
        srv.socket = got
        srv.server_address = srv.socket.getsockname()
    Thread(target=srv.serve_forever, name="the front port", daemon=True).start()
    _FRONT["server"] = srv
    print(f"Orchard answers on port {port} now ({_CODE_NAME})", flush=True)
    return True


def _sign_in_serve(got=None):
    """The sign-in's listener answering from now: on the socket `got` handed over, or bound here. Called under _SIGN_IN_LOCK."""
    srv = _SignInServer(("0.0.0.0", settings.get("SIGN_IN_PORT")), partial(Handler, directory=str(HERE)), bind_and_activate=got is None)
    if got is not None:
        srv.socket.close()
        srv.socket = got
        srv.server_address = got.getsockname()
    Thread(target=srv.serve_forever, name="the sign-in's port", daemon=True).start()
    _FRONT["sign-in"] = srv
    print("another device can sign in on port %d now (%s)" % (srv.server_address[1], _CODE_NAME), flush=True)


def _sign_in_taken(shared):
    """A listener held beside the front port, handed over by the version leaving: it is the sign-in's when its own socket is at the sign-in's port - and is
    closed when it is not, or no password stands. -> whether it is held here now."""
    got = socket.fromshare(shared)
    with _SIGN_IN_LOCK:
        if got.getsockname()[1] != settings.get("SIGN_IN_PORT") or _FRONT.get("server") is None or "sign-in" in _FRONT or not sign_in.is_set():
            got.close()
            return False
        _sign_in_serve(got)
        return True


def _sign_in_turn():
    """THE SIGN-IN'S LISTENER FOLLOWS THE PASSWORD: open while one stands and this process holds the user's port, shut with every connection on it once
    none does. It is never opened beside another process's (Windows lets two hold one port, and would give a device to either)."""
    with _SIGN_IN_LOCK:
        srv, due = _FRONT.get("sign-in"), _FRONT.get("server") is not None and not _LEAVING.is_set() and sign_in.is_set()
        if srv is not None and not due:
            _FRONT.pop("sign-in", None)
            srv.shutdown()
            srv.socket.close()
            with _HELD_LOCK:
                held = list(_HELD.values())
            for h in held:
                h.over()                                   # each page whose session went with the password is told, and leaves, before its connection goes
            for conn in list(srv.conns):
                _cut(conn)
            print("no other device can sign in now: the port is shut", flush=True)
        elif srv is not None:
            srv.turn()
        elif due and not any(p.pid != os.getpid() for p in procs.port_owners(settings.get("SIGN_IN_PORT"))):
            _sign_in_serve()


def _sign_in_turns():
    """_sign_in_turn every SIGN_IN_TURN_S; what fails is said in the log once, until it is another thing."""
    said = None
    while not _LEAVING.is_set():
        try:
            _sign_in_turn()
            said = None
        except Exception as ex:
            why = "%s: %s" % (type(ex).__name__, str(ex)[:200])
            if why != said:
                print("the sign-in's port: %s" % why, flush=True)
            said = why
        time.sleep(SIGN_IN_TURN_S)


def _front_anew(port):
    """The front port bound anew at the address Orchard answers on (APP_ADDRESS) once no other process listens on it (the OS's own table of listeners): the moment with nobody
    answering, from the old one's letting go to this bind, said."""
    while any(p.pid != os.getpid() for p in procs.port_owners(port)):
        time.sleep(0.02)
    t0 = time.perf_counter()
    _front_open(port)
    print("the front port was let go and bound anew at the address Orchard answers on (APP_ADDRESS): nobody answered on it for about %.2f s" % (time.perf_counter() - t0 + 0.02), flush=True)


def _leave_port():
    """Another version holds the port now: stop accepting, tell each page's life held here to move, close the kept connections with no ask on them (a
    page's next ask opens one to the version that holds it), finish the asks in flight; and once no page of this release's own version lives (a life
    reaching here, held or relayed) and it holds no page's stream, exit - with none, at once. Its pages' reads come relayed from the release holding
    the port meanwhile; it writes nothing of the machine's (no page's write reaches it, a relayed ask is recorded where the page asked it). A CONNECTION
    WAITS FOR ITS FIRST ASK FROM ITS OWN ACCEPT: every relayed read comes on a connection of its own, accepted after the leave, and is read a moment
    after it is accepted - a wait counted from the leave's start closed each one caught between the two once FRESH_S had passed, and the release
    holding the port relayed that as 502 'compute child unreachable'."""
    _LEAVING.set()
    with _SIGN_IN_LOCK:
        fronts = [_FRONT.pop(k) for k in list(_FRONT)]
    for front in fronts:
        front.shutdown()
        front.socket.close()
    with _HELD_LOCK:
        held = list(_HELD.values())
    for h in held:
        h.move()
    t0 = time.time()
    free_at = None
    while True:
        fresh = False
        for srv in (*fronts, _OWN.get("server")):
            for conn, state in list(srv.conns.items()) if srv is not None else ():
                if state is True:
                    continue                                                # an ask in flight: waited for
                if state is not False and time.monotonic() - state < FRESH_S:
                    fresh = True                                            # accepted, its first ask on its way
                else:                                                       # kept idle, or accepted and silent for FRESH_S since its accept
                    _cut(conn)
        with _LIVES_LOCK:
            lives = _LIVES_HERE[0]
        with _HELD_LOCK:
            holding = len(_HELD)
        if lives or holding:
            free_at = None
        elif free_at is None:
            free_at = time.time()
        if free_at is not None and ((not fresh and not _ASKS and not _writes_in_flight()) or time.time() - free_at >= DRAIN_S):
            break
        time.sleep(0.1)
    print("left the port: no page of its own lives, the asks in flight have ended, %.1f s" % (time.time() - t0), flush=True)
    os._exit(0)


def _book_from_worker(wport, spec, res):
    """A universe strategy's book asked of the worker (which hands the ask to the engine's child), under this ask's job - the page's bar
    shows the engine's progress; the door's refusal (600 s) is this chip's error, said on the pane. A BOOK IS MADE ONCE FOR EVERY ASK THAT WAITS ON IT, so its making speaks
    for no one of them: it asks as the least asker a book is read to (the route's own statement), and can read no more than that."""
    import derivations as _dv
    import urllib.error
    import urllib.parse
    job = getattr(_dv._TL, "job", None)
    path = "/book?" + urllib.parse.urlencode(dict({"spec": spec, "res": res}, **({"job": job} if job else {})))
    try:
        with _hop(wport, path, asker.narrowest(READS["/book"].askers), machine=True, timeout=3600) as r:   # a child asking for a book is the machine, not the user
            d = json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        body = e.read().decode("utf-8", "replace")
        try:
            why = json.loads(body).get("error") or body
        except ValueError:
            why = body or str(e.code)
        raise ValueError(str(why)[:300])                              # the refusal in its own words (2026-11-03: a Python dict was shown on the chart's line)
    if d.get("error"):
        raise ValueError(d["error"])
    return d


def _serve_compute(port):
    """The COMPUTE child: same code, its own interpreter and GIL, serving the heavy family the
    worker proxies over (/derive, /setups, and their /progress + /cancel); the third child the engine's /backtest (2026-10-29). Spawned and OWNED by
    the serving worker — ORCHARD_SUP_PID here is the WORKER's pid, so the orphan guard exits us
    the second it goes, and a code reload replaces us transitively (new worker -> new child).
    No refresh, no browser, no watchdog, no data worker: compute only. The dataset reloads by
    mtime inside dq._load(), so rebuilt data is picked up the same way the worker picks it up."""
    handler = partial(Handler, directory=str(HERE))
    server = _Server(("127.0.0.1", port), handler)
    server.allow_reuse_address = True
    sup = procs.starter(os.environ.get("ORCHARD_SUP_PID"))
    if sup is not None:
        Thread(target=_orphan_guard, args=(sup, server), daemon=True).start()
    fam, wport = os.environ.get("ORCHARD_FAMILY"), os.environ.get("ORCHARD_WORKER_PORT")
    if fam and fam != "engine" and wport and wport.isdigit():   # THE BOOK IS THE ENGINE'S (2026-11-03): a child of another family asks the worker for a universe strategy's book - this child's lock stays free for its family's asks while the engine's child computes
        import strategy as _eng
        _eng.BOOK_FROM = lambda spec, res, _w=int(wport): _book_from_worker(_w, spec, res)
    Thread(target=_ask_recorder, name="the ask recorder", daemon=True).start()
    Thread(target=_warm_world, daemon=True).start()   # THE CHILD WARMS ITSELF (2026-10-13): the world and the S&P membership loaded now, not inside the page's first ask (the gate's cold compute child answered its first six derives in 25 s each - the boot's 15 s budget blown by a load every ask then waited on)
    print(f"Orchard compute child at http://127.0.0.1:{port}/  (owned by worker pid {sup})")
    server.serve_forever()


def _warm_world():
    """The world as every derive reads it - the exchange's calendar, the facts, the cube mapped, the S&P membership over the kept days - loaded
    once at the start of the process that will serve them, so the first ask pays nothing but its own work (2026-11-07: the calendar was not
    among them, and a new child's first three asks built it three times over, 5.6 s, their cancels waiting on it). And the engine's code
    identity, what every kept run is found by (kept.run_code: its modules imported and their code read - 0.56 s, which a fresh process's
    first strategy run paid inside the ask: a pairs mix's pane 3.5 s against its own 1.5 s). An instance that yields loads nothing while the
    supervisor runs a gate, a landing or the nightly (supervisor_doing.yields), saying so in its log."""
    _sd.yields.until_free(log=lambda line: print(line, flush=True))
    try:
        import dataset_query as dq
        import world as _world
        XT.Calendar.xnys()
        ds = dq._load()
        _world.members_of(ds, "sp500", dq.FLOOR)
        kept.run_code()
    except Exception as ex:
        print("warm: %s" % str(ex)[:160])


def _serve(mode, opt):
    """The serving process itself — a worker under a supervisor, or a lone --no-reload process. ASKED FOR PORT 0, IT SERVES ON THE ONE THE
    SYSTEM GIVES (a suite's server, app/suite.py): bound first, then that port is PORT for everything after - its compute children's door, its
    readiness, its words - so no two servers asked for a port by the system can ever meet on one."""
    global PORT
    _free_port(PORT)        # take over cleanly: kill any stale listener on this port first
    Thread(target=_warm_world, daemon=True).start()   # the worker warms itself too (its /members and /slots read the same world)
    handler = partial(Handler, directory=str(HERE))
    server = _Server((settings.get("APP_ADDRESS"), PORT), handler)   # its own port at the address the machine answers on: this computer only unless the machine's settings say otherwise
    PORT = server.server_address[1]
    server.allow_reuse_address = True                # instant rebind across reloads (HTTPServer sets this already; explicit for intent)
    _OWN["server"] = server
    if "--compute-off" not in opt:                   # the process split (CHILDREN, _Pool); --compute-off = single-process for debugging
        import subprocess

        def _spawn(family):
            s_ = socket.socket()
            s_.bind(("127.0.0.1", 0))                # a port the system gives: the members are as many as the asks need, beside whatever else listens
            cport = s_.getsockname()[1]
            s_.close()
            return cport, subprocess.Popen([sys.executable, str(HERE / "serve.py"), "--compute", str(cport)],
                                           env={k_: v_ for k_, v_ in dict(os.environ, ORCHARD_SUP_PID=procs.said(procs.me()), ORCHARD_WORKER_PORT=str(PORT), ORCHARD_FAMILY=family).items() if k_ != "ORCHARD_SUP_FILE"}, cwd=str(HERE))
        global _POOL
        _POOL = _Pool(_spawn, os.cpu_count() or 1)
        for _name, _takes in CHILDREN:
            for _k in range(_Pool.KEEP):
                _POOL.start(_name)                   # one to work and one to stand ready, warmed from the start; the child knows its family and the worker's door (2026-11-03): a book is asked of the worker, which hands it to the engine's child
        Thread(target=_POOL.retiring, name="the pool's retirement", daemon=True).start()
    worker = mode == "--worker"
    Thread(target=_ask_recorder, name="the ask recorder", daemon=True).start()
    Thread(target=_slo_writer, name="the service level", daemon=True).start()
    if "--front" in opt:                              # the user's port, with nobody else holding it: a machine's first start, or after a crash. A new version beside the one answering is started without it and takes it when it is fit (landing.py)
        _front = opt["--front"]
        _free_port(_front)
        _front_open(_front)
    Thread(target=_sign_in_turns, name="the sign-in's turn", daemon=True).start()
    _ring_turn()                                      # the rings' first turn at the start, before its own port answers: a machine set to keep nothing holds nothing from its start; a setting that cannot be read stops the start, named
    Thread(target=_ring_turns, name="the rings' turn", daemon=True).start()
    if worker:
        Thread(target=_reload_watch, args=(server,), daemon=True).start()     # code change -> exit _RELOAD_EXIT -> supervisor respawns us on new code
        sup = procs.starter(os.environ.get("ORCHARD_SUP_PID"))
        if sup is not None:
            Thread(target=_orphan_guard, args=(sup, server), daemon=True).start()   # supervisor gone -> don't leak
    if "--watchdog" in opt:                           # OPT-IN only. Edge puts idle tabs to SLEEP (timers suspend -> heartbeat dies), so the --open auto-exit once killed the server overnight; default is stay up until replaced.
        Thread(target=_watchdog, args=(server,), daemon=True).start()
    if "--open" in opt and not worker:                # a lone process opens its own browser; under a supervisor the parent already did (a reload must not pop a new window)
        open_url = f"http://localhost:{PORT}/index.html?v={int(time.time() * 1000)}"
        Timer(0.6, lambda: _open_browser(open_url)).start()
    print(f"Orchard {'worker' if worker else 'server'} at http://localhost:{PORT}/  (Ctrl-C to stop)")
    def _first_pass():                                # the data pipeline starts with the server (a cold machine begins its first-time setup at launch, not at the first page load) - beside the port, never before it: a state with no status yet derives one from the store, which held the port shut for as long as that took (2026-11-06)
        try:
            with _refresh_lock:
                (None if _VERIFY else refresh.main())
        except Exception as e:
            refresh.note_error("startup refresh", e)
    Thread(target=_first_pass, name="the first pass asked", daemon=True).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nstopped.")


def _supervise(opt):
    """Pid-stable parent: owns exactly one worker child (the worker binds the port) and respawns it
    when the worker exits with _RELOAD_EXIT (a settled code change). Any OTHER worker exit — watchdog
    auto-exit, crash, Ctrl-C — brings the supervisor down too. We kill the worker on our way out;
    the worker also self-exits if it finds us gone, so even a hard TerminateProcess of the supervisor
    (which runs no cleanup) can't leak it."""
    import subprocess
    import signal
    import atexit
    me = Path(__file__).resolve()
    child_argv = [sys.executable, str(me)] + _modes.write("--worker", {k: v for k, v in opt.items() if k != "--open"}, MODES)   # its worker says its own sentence: the parent's options but --open
    env = dict(os.environ, ORCHARD_SUP_PID=procs.said(procs.me()))
    proc = {"p": None}

    def _kill_worker(*_):
        p = proc["p"]
        if p and p.poll() is None:
            try:
                p.terminate()
                p.wait(timeout=5)
            except Exception:
                try:
                    p.kill()
                except Exception:
                    pass

    atexit.register(_kill_worker)
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            signal.signal(sig, lambda *_: (_kill_worker(), os._exit(0)))
        except (ValueError, OSError, AttributeError):
            pass                                      # SIGTERM may not be settable on every platform

    if "--open" in opt:                                # open the browser ONCE, from here — worker respawns must not pop new windows
        open_url = f"http://localhost:{PORT}/index.html?v={int(time.time() * 1000)}"
        Timer(1.2, lambda: _open_browser(open_url)).start()
    print(f"Orchard supervisor (pid {os.getpid()}) -> worker on http://localhost:{PORT}/  (auto-reloads on code change; Ctrl-C to stop)")
    def _src_snap():                                   # every .py under the repo's viz/ + researchv2/: the code the worker runs on
        d = {}
        for sub in ("app", "library"):
            for f in (me.parent.parent / sub).glob("*.py"):
                try:
                    d[f] = f.stat().st_mtime_ns
                except OSError:
                    pass
        return d

    def _slog(msg):
        """The supervisor's flight recorder (.local/supervisor.log, rolling ~200KB): every death
        used to close its console window WITH the evidence — 'it killed the server again' was
        undiagnosable after the fact (2026-08-28). One line per lifecycle event, survives us."""
        try:
            lg = me.parent.parent / ".local" / "supervisor.log"
            lg.parent.mkdir(exist_ok=True)
            if lg.exists() and lg.stat().st_size > 200_000:
                lg.write_bytes(lg.read_bytes()[-100_000:])
            with open(lg, "a", encoding="utf-8") as f:
                f.write(time.strftime("%Y-%m-%d %H:%M:%S") + " " + msg + "\n")
        except Exception:
            pass

    STARTUP_GRACE = 20                                 # s: a worker that dies this soon after spawn crashed at START (a syntax/import error mid-edit) — code is broken, not the machine
    _slog(f"supervisor up (pid {os.getpid()})")
    crashes = []                                       # recent crash times: the give-up rate limiter
    while True:
        t0 = time.time()
        proc["p"] = subprocess.Popen(child_argv, cwd=str(me.parent), env=env)
        code = proc["p"].wait()
        alive = time.time() - t0
        _slog(f"worker exit code={code} after {alive:.1f}s")
        if code == _RELOAD_EXIT:
            continue                                   # the worker asked for a reload: bring it back on the new code
        if code == 0:
            break                                      # DELIBERATE exit only (watchdog auto-exit, /bye): follow the worker down
        # A CRASH (any nonzero, any age) must not take the service down — 'it killed the server
        # again' (2026-08-28) was crashes escalating to a dead port until launch.bat. Respawn,
        # rate-limited: 4 crashes inside a minute = broken beyond retries, exit loudly.
        crashes = [t for t in crashes if time.time() - t < 60] + [time.time()]
        if len(crashes) >= 4:
            print("worker crashed 4x within a minute — broken beyond retries; exiting.", flush=True)
            _slog("giving up: 4 crashes in 60s")
            break
        if alive < STARTUP_GRACE:
            # crashed at BOOT (usually a mid-edit half-saved file): retry on the next edit OR in
            # 10s, whichever first — the old wait-for-an-edit-only left the port dead for anyone
            # not actively editing
            print(f"worker crashed at start (exit {code}) — retrying on the next edit or in 10s", flush=True)
            base = _src_snap()
            deadline = time.time() + 10
            while _src_snap() == base and time.time() < deadline:
                time.sleep(1)
            time.sleep(1.5)                            # let a mid-flight save settle
            continue
        print(f"worker crashed after {alive:.0f}s (exit {code}) — respawning", flush=True)


if __name__ == "__main__":
    main()
