"""THE WATCHLIST (watchlist.txt in a person's own repository, paths.DATA_HOME: every watched name) - one reader and one writer (2026-10-03: five readers with three
normalizations before, one of them looking in the wrong folder, so its sweep never saw the list). A name is the dataset's form: upper
case, a dot as a dash (BRK.B -> BRK-B). A line's # starts a comment; the writer keeps comments and blank lines; a removed name's line
goes whole.

  names(path=None)        the names, sorted, each once
  add(tk, path=None)      -> names; the file rewritten whole (library/fileio.py) only when the name is new
  remove(tk, path=None)   -> names; likewise only when it was there
  norm(tk)                the dataset's form of a name

Run: python watchlist.py"""
import re
import sys
from pathlib import Path

import fileio
import paths
import env  # noqa: E402,F401                        # where this process stands: where its starter named it, else a session's own (env.stand_as)

PATH = paths.WATCHLIST
TICKER = re.compile(r"^[A-Z][A-Za-z0-9\-]{0,9}$")     # a ticker as the dataset spells it, case kept (CpN is not CPN)


def norm(tk):
    return str(tk).split("#", 1)[0].strip()             # a line: the ticker exactly as the dataset spells it (BRK-B, CpN), a comment after '#' 


def _lines(path):
    p = Path(path or PATH)
    return fileio.read_text(p).splitlines() if p.exists() else []


def names(path=None):
    return sorted({norm(ln) for ln in _lines(path) if norm(ln)})


def add(tk, path=None):
    tk = norm(tk)
    if not TICKER.match(tk):
        raise ValueError("not a ticker: %r" % tk)
    with fileio.folder_lock(Path(path or PATH)):              # ONE WRITER AT A TIME (2026-11-10): live and the dev server change the one list
        lines = _lines(path)
        if tk not in {norm(ln) for ln in lines}:
            fileio.write_text(Path(path or PATH), "\n".join(lines + [tk]) + "\n")
    return names(path)


def remove(tk, path=None):
    tk = norm(tk)
    with fileio.folder_lock(Path(path or PATH)):
        lines = _lines(path)
        kept = [ln for ln in lines if norm(ln) != tk]
        if len(kept) != len(lines):
            fileio.write_text(Path(path or PATH), "\n".join(kept) + ("\n" if kept else ""))
    return names(path)


def _selftest():
    import tempfile
    fails = []
    p = Path(tempfile.mkdtemp(prefix="orchard-watch-")) / "watchlist.txt"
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
    except ValueError:
        pass
    print("RESULT:", "ALL PASS" if not fails else "FAILURES: %s" % fails)
    return not fails


if __name__ == "__main__":
    sys.exit(0 if _selftest() else 1)
