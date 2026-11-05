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

ROOT = Path(__file__).resolve().parent.parent
LOCAL = Path(os.environ.get("ORCHARD_LOCAL") or (ROOT / ".local")).resolve()
STATE = Path(os.environ.get("ORCHARD_STATE") or LOCAL).resolve()      # THE INSTANCE'S OWN STATE (2026-09-26, state vs data): books, ledgers, the broker's memory, the supervisor, logs.
                                                                       # ORCHARD_STATE relocates it ALONE - a verify instance keeps its state apart while reading the machine's price data
IBKR = STATE / "ibkr"          # THE BROKER'S FILES (2026-10-02, one home): the gateway's paper login and config, the live account's
                                #   read-only OAuth keys, the adapter's memory - the INSTANCE's, so a verify instance has none of the
                                #   live machine's (its STATE is its own) and can never open a session with them
DATA = ROOT / "library" / "data"   # THE CURATED FACTS, IN GIT (one home for their paths, 2026-10-03)
MACRO = DATA / "macro.json"        # the macro lines' series
CORRECTIONS = DATA / "corrections.json"   # confirmed corrections the split feed lacks (identity.py)
SUBSECTORS = DATA / "subsectors.json"     # the curated subsector groups
MACHINE_DATA = (LOCAL.parent.parent / "OrchardData").resolve()
DATA_HOME = Path(os.environ.get("ORCHARD_DATA") or MACHINE_DATA).resolve()   # this instance's: the machine's, or a dev server's own copy (serve.py) so the two never write each other's
WATCHLIST = Path(os.environ.get("ORCHARD_WATCHLIST") or (DATA_HOME / "watchlist.txt")).resolve()   # every watched name (watchlist.py): a live version's folder is its code alone, so the supervisor names the live checkout's file
STRATEGIES = Path(os.environ.get("ORCHARD_STRATEGIES") or (DATA_HOME / "saved_strategies_5.json")).resolve()
LINES = Path(os.environ.get("ORCHARD_LINES") or (DATA_HOME / "saved_lines_own.json")).resolve()
LINES_SEED = DATA / "saved_lines_seed.json"   # the definitions the program ships, in git, read from the code's own checkout
BOOKS = Path(os.environ.get("ORCHARD_BOOKS") or (DATA_HOME / "books")).resolve()   # THE BOOKS' DEFINITIONS (2026-10-25, one home): books/*.json in git - the trader reads them every round, the server lists them and writes a new one from the pane; a test server is given a throwaway copy (ORCHARD_BOOKS, set by the suite)
RING = Path(os.environ.get("ORCHARD_RING") or (LOCAL / "ring")).resolve()   # THE MACHINE'S RING (2026-10-28, ring.py): the video segments of its Orchard windows (video/<machine>) - the machine's, whichever server received them (the dev server shares LOCAL); a test server is given its own (ORCHARD_RING, set by the suite). A server's own frame ring (the pages' frames) is under its STATE
MIXES = Path(os.environ.get("ORCHARD_MIXES") or (DATA_HOME / "saved_mixes.json")).resolve()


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
WORLD = DERIVED / "world"      # THE WORLD (2026-10-12, the world program's step 1): the securities' facts by moment (facts.json) and the matrix of a set at a size ({size}/{set}.bin + .json), built from the store through the one accessor - a new location; securities.bin (the per-day dataset) is removed by hand once nothing runs the code that read it
INDEX_LIST = CACHE_ROOT / "index_list"   # THE S&P LIST AS THE PUBLIC TABLES SAID IT, each reply as sent under its revision (index_list.py)
ARCHIVE = LOCAL / "candles_archive"   # THE CANDLE ARCHIVE (2026-10-08): every candle reply Polygon sent, any size, kept as sent (candles_archive.py) - what every derived form is rebuilt from
INGEST = LOCAL / "ingest"      # THE INGEST'S OWN RECORDS (2026-10-08): the split feed and its check, the re-settle marker - what the ingest keeps beside the candle archive (the per-session day files that lived in .local/days_exact are retired: the candle store holds every security's days, built from the archive)
KEPT = Path(os.environ.get("ORCHARD_KEPT") or DERIVED).resolve()   # THE INSTANCE'S KEPT DERIVATIONS (2026-10-31, the frozen world): what this instance computes from the data and keeps - the co-move trees, the group and lineage tables, the engine's kept runs, the kept sizes' candle files. The machine's derived data (the store's published files, the world) stays in DERIVED; ORCHARD_KEPT moves this alone, so a proving instance reads the machine's data and writes only its own
PROVING = LOCAL / "proving"   # THE PROVING HOME (2026-10-31): what a proving instance (the suite's server, the gate's, the standing proving server) keeps of its own while it reads the machine's data as of one moment - its kept derivations (app/proving.py)
for _d in (REF, EARN, QUARTERS, INGEST, DERIVED, INDEX_LIST, WORLD, KEPT):
    _d.mkdir(parents=True, exist_ok=True)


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
