# -*- coding: utf-8 -*-
"""THE RELEASES THIS MACHINE RUNS (2026-11-10: a page stays on the release that served it).

A release is a commit's server in a folder of its own, started by the supervisor on a port the system gives. Several run at once: the one
answering a person (it holds the port a person uses), one warming beside it, and each that has left the port while a page it served is still open.
The supervisor keeps the set in its folder (releases.json) and is its one writer:

  {"current": <the port of the release answering a person>,
   "releases": {<port>: {"sha", "page" (the version of the page files it serves), "pid", "codes" ({name: the code a kind of kept file of
                         its is made by}), "at"}}}

Keyed by the release's port, never by its page: two releases whose page files are the same bytes serve one version of the page, and a
landing that moved no page file leaves the new release serving the old one's pages. What a release says of itself (its page, its codes)
it says at its start (serve.py's /landing?do=page), derived from what it loaded; the supervisor only writes it down.

  path()        the file
  read()        the set as it stands ({} before any supervisor wrote one)
  codes(name)   the codes of `name` every listed release reads: what a sweep of that kind of kept file keeps

Run: python releases.py   the rig
"""
from pathlib import Path

import fileio
import paths
import env  # noqa: E402,F401                        # where this process stands: where its starter named it, else a session's own (env.stand_as)


def path():
    """The machine's supervisor's file: a process reading the machine's data reads the releases of the machine (a dev or proving instance is no release, and finds itself unlisted)."""
    return paths.LOCAL / "supervisor" / "releases.json"


def read(at=None):
    try:
        return fileio.read_json(path() if at is None else at)
    except FileNotFoundError:
        return {}


def codes(name, at=None):
    return {str(r["codes"][name]) for r in (read(at).get("releases") or {}).values() if (r.get("codes") or {}).get(name)}


def _selftest():
    import tempfile
    ok = True

    def chk(label, cond, note=""):
        nonlocal ok
        ok &= bool(cond)
        print(("PASS" if cond else "FAIL"), label, "" if cond else note)
    td = Path(tempfile.mkdtemp(prefix="orchard-releases-"))
    f = td / "releases.json"
    chk("no supervisor has written the set: none", read(f) == {} and codes("members", f) == set())
    fileio.write_json(f, {"current": 61001, "releases": {"61001": {"sha": "b", "page": "p2", "codes": {"members": "k2"}}, "60990": {"sha": "a", "page": "p1", "codes": {"members": "k1"}},
                                                           "61010": {"sha": "c", "page": "p2"}}})
    chk("THE CODES EVERY LISTED RELEASE READS: each one's own word, a release that said none adds none", codes("members", f) == {"k1", "k2"}, codes("members", f))
    print("RESULT:", "ALL PASS" if ok else "FAILURES")
    return ok


if __name__ == "__main__":
    import sys
    sys.exit(0 if _selftest() else 1)
