"""Machine-LOCAL locations for the downloaded market data (the caches + the day store).

Per-machine, NEVER synced: a machine fetches and builds its own data, under the
(gitignored) .local/ beside its checkout. A sync of a multi-GB cache once left
half-built data mid-sync (the 2026-08-11 and 2026-07-21 incidents that forced the
completeness/collapse guards); the data is deterministic from the vendor's source,
so a machine that builds its own needs nothing from another.

ORCHARD_LOCAL (env) relocates the whole local root — the GARDEN_STATE_DIR pattern: a
cold-start rehearsal points it at an empty temp dir and the real store is untouched.
"""

import os
import re
from pathlib import Path

import scratch                                                          # THIS PROCESS'S SCRATCH stands before anything is written: the one place a process writes what is its alone (scratch.py)

ROOT = Path(__file__).resolve().parent.parent
CODE_FOLDERS = ("app", "library")                                       # THE PRODUCT'S CODE: what the gate checks out and the machine runs - where every rig lives (supervisor.rigs_held) and where no file names a temp place of its own (scratch.raw_makers)
SETUP = ("CLAUDE.md", ".claude/settings.json", ".claude/hooks", "docs/design_log.md")   # THE SETUP: an installation's own files (instructions, editor's settings and guards, design log), never the product's - not in git (.gitignore; app/public_rig.py fails one tracked), kept by the backup (backup.default_set)
LOCAL = Path(os.environ.get("ORCHARD_LOCAL") or (ROOT / ".local")).resolve()
STATE = Path(os.environ.get("ORCHARD_STATE") or LOCAL).resolve()      # THE INSTANCE'S OWN STATE (2026-09-26, state vs data): books, ledgers, the broker's memory, the supervisor, logs.
SUPERVISOR_PORT = 8700                                                  # THE MACHINE'S SUPERVISOR answers here: its page, its status, and the door's /review
                                                                       # ORCHARD_STATE relocates it ALONE - a verify instance keeps its state apart while reading the machine's price data
IBKR = STATE / "ibkr"          # THE BROKER'S FILES (2026-10-02, one home): the installed gateway and its logs, the live account's OAuth key
                                #   files, the adapter's memory - the INSTANCE's, so a verify instance has none of the live machine's (its
                                #   STATE is its own) and can never open a session with them; what a person types for the broker is settings (library/brokers)
DATA = ROOT / "library" / "data"   # THE CURATED FACTS, IN GIT (one home for their paths, 2026-10-03)
MACRO = DATA / "macro.json"        # the macro lines' series
CORRECTIONS = DATA / "corrections.json"   # confirmed corrections the split feed lacks (identity.py)
SUBSECTORS = DATA / "subsectors.json"     # the curated subsector groups
CHECKOUT = LOCAL.parent                                                # THE MACHINE'S CHECKOUT: the one its data root (.local) sits in - the live one, whichever version's folder or worktree a process runs from
MACHINE_DATA = (CHECKOUT.parent / "OrchardData").resolve()   # THE USER'S SAVED WORK: its own private repository beside the checkout, committed and pushed as it changes (app/backup.py); the code holds only what it ships
DATA_HOME = Path(os.environ.get("ORCHARD_DATA") or MACHINE_DATA).resolve()   # THE USER'S ONE SAVED WORK (one list for the machine): every server on the machine's data reads and writes the same files, each format its own file, every save under the folder's one lock (fileio.folder_lock); a test server is given throwaway copies by name (proving.prepare)
WATCHLIST = Path(os.environ.get("ORCHARD_WATCHLIST") or (DATA_HOME / "watchlist.txt")).resolve()   # every watched name (watchlist.py): a live version's folder is its code alone, so the supervisor names the live checkout's file
def sessions_memory(root=None):
    """THE SESSIONS' MEMORY OF A CHECKOUT (default: the machine's): the folder Claude Code keeps it in, under the home folder's .claude/projects,
    named by the checkout's absolute path with every character that is not a letter or a digit as "-" - derived, so no machine's drive is
    written here, and a machine with no sessions has no such folder."""
    return Path.home() / ".claude" / "projects" / re.sub(r"[^A-Za-z0-9]", "-", str(Path(root or CHECKOUT))) / "memory"


def machine_made(store):
    """WHO MADE A SAVED STRATEGY: the machine's half of a saved list - a file of the same format beside the user's (`store`), holding what an ask marked
    as the machine's saved. Derived from the user's file's location, never named apart: a throwaway copy of the list (a rig's, a proving server's) has
    its machine's half beside it, so no environment can pair a copy of the user's with the real machine's file, or the reverse."""
    p = Path(store)
    return p.with_name(p.stem + "_machine" + p.suffix)


STRATEGIES = Path(os.environ.get("ORCHARD_STRATEGIES") or (DATA_HOME / "saved_strategies_5.json")).resolve()   # YOUR SAVED STRATEGIES (saved_strategies.py; one list for the machine): the checkout the machine's data root sits in - the live one - beside the watchlist; a test server is given its own copy (ORCHARD_STRATEGIES, set by the suite). Each format its own location: saved_strategies_4.json holds the rows of 2026-10-18's evening (a number compared with an amount over its candle's trading time says per which candle size); saved_strategies_3.json held the morning's (a side at one moment or the highest / lowest of a stretch, a row on each of its last n candles, the book's lines); saved_strategies_2.json held 2026-10-17's (each line its execution and share, at entry, + k x line); saved_strategies.json held 2026-10-16's (every line at any of its candles), strategies.json the price words
STRATEGIES_MACHINE = machine_made(STRATEGIES)   # THE MACHINE'S SAVED STRATEGIES (saved_strategies.py): the same format beside the user's, created by the machine's first save; who made an entry is which file holds it
LINES = Path(os.environ.get("ORCHARD_LINES") or (DATA_HOME / "saved_lines_own.json")).resolve()   # YOUR SAVED LINES (library/lines.py; ONE LANGUAGE): the user's, one store for the machine, untracked, beside the saved strategies (a test server is given a throwaway copy)
LINES_SEED = DATA / "saved_lines_seed.json"   # the definitions the program ships, in git, read from the code's own checkout
BOOKS = Path(os.environ.get("ORCHARD_BOOKS") or (DATA_HOME / "books_2")).resolve()   # THE BOOKS' DEFINITIONS (2026-10-25, one home). Each format its own location: books_2 holds the books whose rule names a saved strategy ("saved:<name>") or a saved mix; books held a strategy's spec (filled by `books.py --fill`) - the trader reads them every round, the server lists them and writes a new one from the pane; a test server is given a throwaway copy (ORCHARD_BOOKS, set by the suite), and a verify instance's are its own (serve.py: the books run on live alone)
RING = Path(os.environ.get("ORCHARD_RING") or (LOCAL / "ring")).resolve()   # THE MACHINE'S RING (2026-10-28, ring.py): the video segments of its Orchard windows (video/<machine>) - the machine's, whichever server received them; a test server is given its own (ORCHARD_RING, set by the suite). A server's own frame ring (the pages' frames) is under its STATE
COMPUTER = Path(os.environ.get("ORCHARD_COMPUTER") or (Path(os.environ.get("LOCALAPPDATA") or (Path.home() / "AppData" / "Local")) / "Orchard" / "computer")).resolve()   # THE COMPUTER'S OWN HOME: facts of this computer - its memory - shared by every process on it whatever data root it reads (the live server, every proving instance, a gate's suite); never a folder of a data root. A rig that exercises them stands on a hand home of its own (ORCHARD_COMPUTER), so a hand making never reaches the computer's record
MAKING = COMPUTER / "making.json"   # THE COMPUTER'S MAKING RECORD: the largest peak private memory a process making a strategy's run has held (strategy.py, the makings' one count) - once on the computer, read by every instance
MAKINGS = COMPUTER / "makings"      # THE MAKINGS' ONE COUNT: a turn file per strategy's run being made on the computer, held by the process making it (strategy.py) - every engine child of every instance reads and takes them, so instances yield to each other's makings
WANTS = COMPUTER / "wants"          # THE PROCESSES' WANTS ON THE COMPUTER (kept_want): a file per process and kept file it waits on, held while it waits - only wants live here, so a look costs what is wanted, never what is kept


def stand_rig(prefix):
    """A RIG'S HAND THINGS: a fresh folder of its own -> its path; from here this process, and every process it starts, reads its own state
    (STATE, IBKR) and the computer's facts (COMPUTER, MAKING, MAKINGS) from it - so a rig that exercises the makings or its own record never
    reaches the computer's record of its peak, a peer rig's turns or the state of the root it was handed. What a module took from paths at its
    import (refresh's status file) keeps the root it was handed: a rig that writes those stands before it imports them."""
    global STATE, IBKR, COMPUTER, MAKING, MAKINGS, WANTS
    home = Path(scratch.folder(prefix)).resolve()
    os.environ["ORCHARD_STATE"], os.environ["ORCHARD_COMPUTER"] = str(home / "state"), str(home / "computer")
    STATE, COMPUTER = home / "state", home / "computer"
    IBKR, MAKING, MAKINGS, WANTS = STATE / "ibkr", COMPUTER / "making.json", COMPUTER / "makings", COMPUTER / "wants"
    return home


RING_OUTBOX = scratch.HANDED / "orchard_ring_capture"   # THE SCREEN RECORDER'S OUTBOX (ring_capture.py): each machine's segments as ffmpeg writes them, until they are sent to the ring - kept across the recorder's restarts, so never its scratch; in the temp folder its starter handed it, where it always stood
RING_REVIEW = scratch.HANDED / "orchard_ring_review"   # A RING REVIEW'S FRAMES AND SHEETS (ring.py review, unless --out names another folder): what a person opens after the review ends, so never the review's scratch; in the temp folder it was handed, where it always stood


MIXES = Path(os.environ.get("ORCHARD_MIXES") or (DATA_HOME / "saved_mixes.json")).resolve()   # YOUR SAVED MIXES: beside the saved strategies, the same one-list rule (a test server is given a throwaway copy)


def books_dir(state=None):
    """The books' ledgers under an instance's state (default: this instance's)."""
    return Path(state or STATE) / "state" / "books"


def round_file(state=None):
    """The trader's round marker under an instance's state (default: this instance's)."""
    return Path(state or STATE) / "state" / "round.json"


def verify_state(root=None):
    """A verify instance's own state beside a checkout (default: this one): serve.py --verify, the suite and the gate's worktree."""
    return Path(root or ROOT) / ".local" / "verify"


CACHE_ROOT = LOCAL / "cache"
REF = CACHE_ROOT / "reference2"   # what Polygon said about each name (name / type / share counts / CIK / SIC / live), each statement with its moment (reference.py; 2026-10-19, a new location: the format changed)
EARN = CACHE_ROOT / "earn"     # 8-K item-2.02 (earnings-announcement) dates per ticker, from EDGAR
QUARTERS = CACHE_ROOT / "quarters"  # quarterly filed fundamentals per ticker, ONE source (EDGAR XBRL companyfacts): revenue, net income, diluted EPS, operating income, D&A, interest, tax, other (-> P/E, EPS bars, the Fundamentals panel)
DERIVED = LOCAL / "derived"    # REBUILT FROM THE STORE, NEVER A SOURCE: the dataset (the per-name view the server slices) and the derived caches — disposable, per machine (state-vs-data: a derived artifact does not live beside the code)
WORLDS = DERIVED / "worlds"    # THE ROOT OF EVERY WORLD (the world program's step 1: the securities' facts by moment and the matrix of a set at a size, built from the store through the one accessor): a world's folder is named by the code that builds it, never by a person - world.location() owns it, the same builder the same folder, another builder another; a code whose world does not stand yet has it made by its own pass before its gate
INDEX_LIST = CACHE_ROOT / "index_list"   # THE S&P LIST AS THE PUBLIC TABLES SAID IT, each reply as sent under its revision (index_list.py)
ARCHIVE = LOCAL / "candles_archive"   # THE CANDLE ARCHIVE (2026-10-08): every candle reply Polygon sent, any size, kept as sent (candles_archive.py) - what every derived form is rebuilt from
INGEST = LOCAL / "ingest"      # THE INGEST'S OWN RECORDS (2026-10-08): the split feed and its check, the re-settle marker - what the ingest keeps beside the candle archive (the per-session day files that lived in .local/days_exact are retired: the candle store holds every security's days, built from the archive)
PROVING = LOCAL / "proving"   # THE PROVING HOME (2026-10-31): what a proving instance (the suite's server, the gate's) keeps of its own while it reads the machine's data as of one moment - its kept derivations (app/proving.py)
PROVING_KEPT = PROVING / "kept"   # the kept derivations of every process the supervisor named no "kept" for: every proving instance, a bench, a rig, a session's own process (keyed by what they read, so they share it)
MACHINE_KEPT = DERIVED   # THE MACHINE'S KEPT ROOT: where the supervisor's duties that hold "kept" keep what they compute (live, the refresh, the trader, the maker)
RESEARCH = LOCAL / "research"   # THE RESEARCH HOME (app/research.py): each research bench's kept state and its record, by the moment it stands at, and the ledger of every judgment - beside the proving home; a bench's kept derivations are the proving home's (keyed by what they read)
KEPT_ROOTS = (MACHINE_KEPT, PROVING_KEPT)   # THE MACHINE'S KEPT ROOTS: the duties' and every other process's - every folder the machine's keeper (keeper.py) walks

WORLD_SAID, SAVED_WORK, BOOKS_KIND, KEPT_WORD, NEW = "world", "saved", "books", "kept", "new"
GRANT_WORDS = (WORLD_SAID, SAVED_WORK, BOOKS_KIND, KEPT_WORD, NEW)   # WHAT A DUTY MAY WRITE BEYOND ITS OWN RECORD, word by word (the supervisor names a duty's words where it names the duty)


SAID, LAID = "said", "laid"   # THE TWO KINDS OF THE WORLD'S LOCATIONS: what an outside source said, kept as sent; what is laid from it by this code


def archive_index():
    """WHERE THE INDEXES OF THE CANDLE ARCHIVE'S PACKS ARE KEPT (candles_archive), one format in one folder: a new format is a new name here."""
    return DERIVED / "archive_index"


def locations(state=None):
    """EVERY LOCATION A GRANT NAMES, ONE DEFINITION -> {name: (folder, the grant word that writes it, its kind)}. The world's (word "world"): what
    the outside sources said, kept as sent - the candle archive, the ingest's records, the cache's statements (reference, filings, the index's
    list, the identity ledger) - and what this code lays from it - the store, the archive's index, the world (facts, matrix, cubes). The user's saved
    work (OrchardData); the books' ledgers and the broker's files of an instance's state (default: this instance's); the machine's kept root.
    Each code says its own (python paths.py --locations): two codes name the same location or differ, and a location is one format. The world's
    folder is asked of its owner as this is asked (world.location: named by the code that builds it), never named here a second time."""
    import world                                                        # the owner of the world's location, asked at the call: it stands above this layer, so it is never imported at this one's load
    st = Path(state or STATE)
    return {"archive": (ARCHIVE, WORLD_SAID, SAID), "ingest": (INGEST, WORLD_SAID, SAID), "cache": (CACHE_ROOT, WORLD_SAID, SAID),
            "store": (DERIVED / "store", WORLD_SAID, LAID), "archive index": (archive_index(), WORLD_SAID, LAID),"world": (world.location(), WORLD_SAID, LAID),
            "saved work": (DATA_HOME, SAVED_WORK, SAVED_WORK), "ledgers": (books_dir(state), BOOKS_KIND, BOOKS_KIND), "broker": (st / "ibkr", BOOKS_KIND, BOOKS_KIND),
            "kept root": (MACHINE_KEPT, KEPT_WORD, KEPT_WORD)}


def kinds(state=None):
    """THE FOLDERS EACH WORD OF A GRANT NAMES -> {word: (folders)}, derived from locations()."""
    out = {}
    for folder, word, _kind in locations(state).values():
        out.setdefault(word, ())
        out[word] += (folder,)
    return out


def holds(*names):
    """WHETHER THIS PROCESS MAY WRITE EACH LOCATION NAMED (locations()): it holds the word that writes it (grant), or - holding "new" - the location
    is one this code lays that the release answering does not name (new_locations). A stage of a duty that writes a location runs only where its
    process holds it; elsewhere it is the other writer's, and the process reads what that writer made."""
    at = locations()
    return all(at[n][1] in _GRANT or (NEW in _GRANT and n in (new_locations() or {})) for n in names)


def answering(name):
    """WHETHER THE LOCATION THIS CODE NAMES `name` IS THE ONE THE RELEASE ANSWERING READS: always, for a process holding nothing new; for one holding
    "new", only when the answering release said its locations (new_locations) and this one is among them - what is not known is not answering."""
    if NEW not in _GRANT:
        return True
    new = new_locations()
    return new is not None and name not in new


class Behind(Exception):
    """A LOCATION THIS PROCESS READS AND DOES NOT WRITE IS BEHIND WHAT IT MUST HOLD: its writer has not brought it current. The pass that reads it
    waits on that writer (it is asked again), it never takes the location as it is: `location` names it (locations())."""

    def __init__(self, location, words):
        super().__init__(words)
        self.location = location


_NEW = []


def new_locations():
    """THE LAID LOCATIONS THIS CODE NAMES THAT THE RELEASE ANSWERING DOES NOT, read once: this process's own locations against the answering
    release's own word (its /landing?do=page: its locations as its code names them, on ORCHARD_ANSWERING_PORT). A location of what an outside
    source said is never new (it is filled by asking the source, which only the duty holding every word does). -> {name: folder}, or None when the
    answering release did not say its locations: nothing is known to be new, so nothing is held as new (why_unknown says what the ask got)."""
    if not _NEW:
        theirs, why = _answering_locations()
        _NEW.append((_new_against(theirs), why, theirs))
    return _NEW[0][0]


def answering_location(name):
    """THE FOLDER THE RELEASE ANSWERING NAMES FOR A LOCATION, as its own word said it (the same read as new_locations, read once): where its readers
    read that location - a candidate's pass reads what the answering world holds there. None when it did not say its locations, or names no such one."""
    new_locations()
    theirs = _NEW[0][2]
    return None if not theirs or name not in theirs else Path(theirs[name])


def why_unknown():
    """What the ask of the answering release's locations got when it did not say them, in words a person reads where the pass waits; None when it said them."""
    new_locations()
    return _NEW[0][1]


def ask_landing(port, what, body=b""):
    """THE ONE ASK OF A SERVER'S LANDING DOOR (/landing?<what> on the machine's own address): a POST, as serve.py answers it (its do_POST
    alone - a GET there is refused 405, Allow: POST). landing._landing is this same ask from the layer above, and asks through it. -> its json."""
    import json
    import urllib.request
    q = urllib.request.Request("http://127.0.0.1:%d/landing?%s" % (int(port), what), method="POST", data=body)
    with urllib.request.urlopen(q, timeout=30) as r:
        return json.loads(r.read().decode("utf-8"))


def _answering_locations():
    """The answering release's locations as its page says them -> (locations, None), or (None, what the ask got: no port named, the HTTP status, the error's own words)."""
    import urllib.error
    port = os.environ.get("ORCHARD_ANSWERING_PORT")
    if not port:
        return None, "no answering release named (ORCHARD_ANSWERING_PORT)"
    try:
        theirs = ask_landing(port, "do=page").get("locations")
    except urllib.error.HTTPError as e:
        return None, "port %s: HTTP %d" % (port, e.code)
    except (OSError, ValueError) as e:
        return None, "port %s: %s: %s" % (port, type(e).__name__, str(e)[:200])
    return (theirs, None) if theirs else (None, "port %s: its page names no locations" % port)


def _new_against(theirs):
    if theirs is None:
        return None
    named = {Path(f).resolve() for f in theirs.values()}
    return {n: f for n, (f, _w, k) in locations().items() if k == LAID and Path(f).resolve() not in named}


def _granted():
    """THIS PROCESS'S GRANT, read once at its birth -> a frozenset of GRANT_WORDS (empty: none). The words are a duty's: the supervisor names them
    where it names the duty (ORCHARD_GRANT), and they are handed down unchanged to what the duty starts. WHO VOUCHES FOR THEM is the process that
    holds them and started this one's tree: for the process the supervisor itself names, the supervisor its pid file names (ORCHARD_GRANT_SUP),
    running, with this process's own starter (ORCHARD_SUP_PID) running; for anything further down, the process that held them when it started
    this one - it says so in its own environment as it reads its grant (ORCHARD_GRANT_BY: itself), so a release kept across the supervisor's
    restart vouches for the children it starts while no supervisor runs. Either way this process must be a descendant of who vouches (procs.tree:
    the system's own table), so a copied environment outside that tree holds none; and a frozen process holds none (exchange_time.frozen: a
    proving instance reads the machine's data as it stood, it writes none). A rig, a gate's rig, the gate's suite, the nightly, the standing
    proving server, a bench and a session's process are named none. A PROCESS HOLDS ONLY WORDS ITS OWN CODE KNOWS: a word named that this code does
    not know (GRANT_WORDS) - named by a supervisor of other code, a word added, removed or renamed in either direction - grants nothing, and is
    said once, here at the process's birth, on its stderr (where a duty's birth lines reach its log)."""
    named = [w for w in (os.environ.get("ORCHARD_GRANT") or "").split(",") if w]
    unknown = sorted(set(named) - set(GRANT_WORDS))
    if unknown:
        import sys
        print("paths: the grant names %s, which this code does not know (its words: %s): not held" % (", ".join(unknown), ", ".join(GRANT_WORDS)), file=sys.stderr, flush=True)
    words = frozenset(named) & frozenset(GRANT_WORDS)
    if not words:
        return frozenset()
    import exchange_time as XT
    import procs
    if XT.frozen():
        return frozenset()
    if os.environ.get("ORCHARD_GRANT_BY"):
        who = procs.heard(os.environ["ORCHARD_GRANT_BY"])          # the holder that started this tree, as it said itself
    else:
        try:
            who = procs.heard(Path(os.environ["ORCHARD_GRANT_SUP"]).read_text(encoding="utf-8")) if os.environ.get("ORCHARD_GRANT_SUP") else None
        except OSError:
            who = None
        if not procs.running(procs.starter(os.environ.get("ORCHARD_SUP_PID"))):
            return frozenset()
    if not procs.running(who) or procs.me() not in procs.tree(who):
        return frozenset()
    os.environ["ORCHARD_GRANT_BY"] = procs.said(procs.me())       # what this process starts holds what it holds, while it runs and is their ancestor
    return words


_GRANT = _granted()


def grant():
    """THE ONE READ OF THIS PROCESS'S GRANT: the words of GRANT_WORDS it holds (_granted, read once at its birth)."""
    return _GRANT


KEPT = Path(os.environ.get("ORCHARD_KEPT") or (MACHINE_KEPT if KEPT_WORD in _GRANT else PROVING_KEPT)).resolve()   # THE INSTANCE'S KEPT DERIVATIONS (2026-10-31, the frozen world): what this instance computes from the data and keeps - the co-move trees, the group and lineage tables, the engine's kept runs, the kept sizes' candle files. The machine's kept root for a duty named "kept", the proving home's for every other process (a rig keeps nothing in the machine's); ORCHARD_KEPT names it outright (a proving instance's)
KEPT_KINDS = ("comove_by_id", "groups", "lineage", "members", "runs", "tables", "universe_books")   # THE KEPT DERIVATIONS' FOLDERS under a kept root: each a pure function's answers, keyed by what it read - removing one changes nothing but the time of its next making
KEPT_MEMORY = "chains_"            # a kept file named so is MEMORY, not a derivation (the co-move chains: what the continuity learnt in the order the windows were asked; made again it would be another) - never the keeper's


def kept_dir(kind):
    """THE ONE WAY TO A KEPT FOLDER: this instance's KEPT / kind, for a kind the keeper walks - a kept folder it does not know cannot be made."""
    if kind not in KEPT_KINDS:
        raise ValueError("%r is no kept kind: a kept folder is one of paths.KEPT_KINDS, so the machine's keeper walks it" % (kind,))
    return KEPT / kind


def kept_lock(kept_file):
    """A KEPT FILE'S LOCK (fileio.FileLock, 2026-12-16): <file>.making, held by the one process making it on the machine. A lock's file is
    where processes meet: it stands while its kept file stands and goes with it (keeper) - one known name beside it, never looked for."""
    kept_file = Path(kept_file)
    return kept_file.with_name(kept_file.name + ".making")


def kept_lock_of(name):
    """The name of the kept file whose lock is named `name` (kept_lock), or None when `name` names no kept file's lock."""
    m = re.fullmatch(r"(.+)\.making", name)
    return m.group(1) if m else None


def _folder_of(kept_file):
    """WHERE A KEPT FILE LIES, AS A WANT NAMES IT: its folder, whole and in the system's own case, as a short digest - two kept roots are two
    folders, so the wants of one key never meet another root's (a rig's scratch, a proving instance, live)."""
    import hashlib
    f = os.path.normcase(os.path.abspath(kept_file))
    return hashlib.sha1(os.path.dirname(f).encode("utf-8")).hexdigest()[:16], os.path.basename(f)


def kept_want(kept_file, by):
    """A PROCESS'S WANT OF A KEPT FILE (2026-12-16, kept.wanting): WANTS/<its folder>.<its name>.<by>, held by the process `by` (procs.said)
    while it has asks waiting on it. A want is a fact of the processes running now, not of the kept file: it lives where only wants live."""
    d, n = _folder_of(kept_file)
    return WANTS / ("%s.%s.%s" % (d, n, by))


def kept_wants(kept_file):
    """The wants of the kept file standing now (kept_want): one look at the wants, what is kept never read."""
    d, n = _folder_of(kept_file)
    return _wants(d + "." + n + ".", whole=True)


def kept_wants_in(folder):
    """The wants of every kept file in `folder` standing now (kept_want): one look at the wants."""
    return _wants(_folder_of(Path(folder) / "_")[0] + ".", whole=False)


def all_wants():
    """Every want on the computer standing now (kept_want)."""
    return _wants("", whole=False)


def _wants(prefix, whole):
    """The wants whose names begin `prefix` - with `whole`, those whose rest is the wanting process alone (a kept file named longer is another)."""
    try:
        with os.scandir(WANTS) as it:
            return [Path(e.path) for e in it if e.name.startswith(prefix) and not (whole and "." in e.name[len(prefix):])]
    except FileNotFoundError:
        return []


def want_by(want):
    """The process holding the want at `want` (kept_want), as procs.said wrote it."""
    return Path(want).name.rsplit(".", 1)[-1]


def fact_file(folder, ticker):
    """The per-ticker fact file for `ticker` (dash form) under `folder`, CASE-SAFE: Polygon spells share
    classes / warrants / preferreds with a lowercase suffix (BRK-B's sibling "BRKb"? no — "ADSw", "ALpA",
    "AAICpB") and treats them as distinct symbols from their uppercase twins ("ADSW"), but Windows and macOS
    filesystems fold case, so `ADSw.json` and `ADSW.json` would be ONE file. Every lowercase letter is
    written as `_x` (underscore never occurs in a symbol): ADSw -> ADS_w.json. fact_ticker() inverts it."""
    return folder / (re.sub(r"[a-z]", lambda m: "_" + m.group(0), ticker) + ".json")


def fact_ticker(filename):
    """Inverse of fact_file: 'ADS_w.json' -> 'ADSw'."""
    stem = filename[:-5] if filename.endswith(".json") else filename
    return re.sub(r"_([a-z])", lambda m: m.group(1), stem)


if __name__ == "__main__":
    import env  # noqa: F401                         # where this process stands: where its starter named it (env.stand_as)
    import json
    import sys
    if "--locations" in sys.argv:                  # WHAT THIS CODE NAMES: every location a grant names, as this checkout's paths names it
        print(json.dumps({n: [str(f), w, k] for n, (f, w, k) in locations().items()}))
