"""THE WATCHLIST (watchlist.txt in the data repository, paths.DATA_HOME: every watched name) - one reader and one writer (2026-10-03: five readers with three
normalizations before, one of them looking in the wrong folder, so its sweep never saw the list). A name is the dataset's form: upper
case, a dot as a dash (BRK.B -> BRK-B). A line's # starts a comment; the writer keeps comments and blank lines; a removed name's line
goes whole.

  names(path=None)        the names as written, sorted, each once
  add(tk, path=None, same=None)      -> names; the file rewritten whole (library/fileio.py) only when the name is new
  remove(tk, path=None, same=None)   -> names; likewise only when it was there
  norm(tk)                the dataset's form of a name

A line is a NAME KEPT OUTSIDE THE WORLD - a security's permanent id, or a ticker - and is never respelt here. `same`: what a name names
(the server's is dataset_query.own_id: the security under its record's id), so a name added while a line already names its security writes
nothing, and a remove takes every line naming the security, whichever id it was written with.

Run: python watchlist.py"""
import re
import sys
from pathlib import Path

import fileio
import paths
import env  # noqa: E402,F401                        # where this process stands: where its starter named it, else a session's own (env.stand_as)

PATH = paths.WATCHLIST
TICKER = re.compile(r"^[A-Z][A-Za-z0-9\-]{0,9}$")     # a ticker as the dataset spells it, case kept (CpN is not CPN)


def _a_name(tk):
    """A watched name: a security's permanent id (identity.ID_FORM) or a ticker as the dataset spells it."""
    import identity
    return bool(TICKER.match(tk) or identity.ID_FORM.fullmatch(tk))


def norm(tk):
    return str(tk).split("#", 1)[0].strip()             # a line: the ticker exactly as the dataset spells it (BRK-B, CpN), a comment after '#' 


def _lines(path):
    p = Path(path or PATH)
    return fileio.read_text(p).splitlines() if p.exists() else []


def names(path=None):
    return sorted({norm(ln) for ln in _lines(path) if norm(ln)})


def _same(same):
    return same or (lambda x: x)


def add(tk, path=None, same=None):
    tk, same = norm(tk), _same(same)
    if not _a_name(tk):
        raise ValueError("%s is not a name: a watched name is a ticker or a security's id" % (tk or "an empty name"))   # said as a person reads it, at the star that asked
    with fileio.folder_lock(Path(path or PATH)):              # ONE WRITER AT A TIME (2026-11-10): every server on the machine's data changes the one list
        lines = _lines(path)
        if same(tk) not in {same(norm(ln)) for ln in lines if norm(ln)}:
            fileio.write_text(Path(path or PATH), "\n".join(lines + [tk]) + "\n")
    return names(path)


def remove(tk, path=None, same=None):
    tk, same = norm(tk), _same(same)
    with fileio.folder_lock(Path(path or PATH)):
        lines = _lines(path)
        kept = [ln for ln in lines if not norm(ln) or same(norm(ln)) != same(tk)]
        if len(kept) != len(lines):
            fileio.write_text(Path(path or PATH), "\n".join(kept) + ("\n" if kept else ""))
    return names(path)


def _selftest():
    import scratch
    fails = []
    p = Path(scratch.folder(prefix="orchard-watch-")) / "watchlist.txt"
    p.write_text("# my names\nAAPL\nBRK-B  # berkshire\n\nMSFT\n", encoding="utf-8")
    if names(p) != ["AAPL", "BRK-B", "MSFT"]:
        fails.append("read: each line's ticker, comments and blanks skipped: %s" % names(p))
    if add("NVDA", p) != ["AAPL", "BRK-B", "MSFT", "NVDA"] or "# my names" not in p.read_text(encoding="utf-8"):
        fails.append("add: the name in its form, the comments kept")
    if add("CpN", p) != ["AAPL", "BRK-B", "CpN", "MSFT", "NVDA"] or remove("CPN", p) != ["AAPL", "BRK-B", "CpN", "MSFT", "NVDA"]:
        fails.append("a ticker is exact: CpN (Citigroup's preferred N) is kept as written and is not CPN (Calpine)")
    remove("CpN", p)
    before = p.read_text(encoding="utf-8")
    add("BRK-B", p)
    if p.read_text(encoding="utf-8") != before:
        fails.append("add of a name already there rewrites nothing")
    if remove("BRK-B", p) != ["AAPL", "MSFT", "NVDA"] or "berkshire" in p.read_text(encoding="utf-8"):
        fails.append("remove: the line goes whole, by the name's form")
    try:
        add("not a ticker", p)
        fails.append("a bad ticker refused")
    except ValueError as ex:
        if str(ex) != "not a ticker is not a name: a watched name is a ticker or a security's id":
            fails.append("a refusal says the name as a person reads it: %s" % ex)
    # A LINE IS A NAME KEPT OUTSIDE THE WORLD, MATCHED BY ITS SECURITY: OLD@2020-01-01 and NEW@2018-01-02 name one security (`same`, as the
    # server's dataset_query.own_id answers) - adding the record's id beside the kept line writes nothing, removing it takes the kept line, and
    # the lines are never respelt; an id is a name the list takes
    q = Path(scratch.folder(prefix="orchard-watch-")) / "watchlist.txt"
    q.write_text("# kept\nOLD@2020-01-01\nMSFT@2018-01-02\n", encoding="utf-8")
    same = lambda x: {"OLD@2020-01-01": "NEW@2018-01-02"}.get(x, x)
    before = q.read_text(encoding="utf-8")
    got = (add("NEW@2018-01-02", q, same=same), q.read_text(encoding="utf-8") == before, remove("NEW@2018-01-02", q, same=same), q.read_text(encoding="utf-8"), add("NEW@2018-01-02", q))
    if got != (["MSFT@2018-01-02", "OLD@2020-01-01"], True, ["MSFT@2018-01-02"], "# kept\nMSFT@2018-01-02\n", ["MSFT@2018-01-02", "NEW@2018-01-02"]):
        fails.append("A LINE IS A NAME KEPT OUTSIDE THE WORLD, MATCHED BY ITS SECURITY: an add of a security a line already names writes nothing, a remove takes every line naming it, nothing is respelt, an id is a name: %r" % (got,))
    print("RESULT:", "ALL PASS" if not fails else "FAILURES: %s" % fails)
    return not fails


if __name__ == "__main__":
    sys.exit(0 if _selftest() else 1)
