"""THE WATCHLIST (library/data/watchlist.txt, in git: every watched name) - one reader and one writer (2026-10-03: five readers with three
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

PATH = Path(__file__).resolve().parent / "data" / "watchlist.txt"
TICKER = re.compile(r"^[A-Z][A-Z0-9\-]{0,9}$")


def norm(tk):
    return str(tk).split("#", 1)[0].strip().upper().replace(".", "-")


def _lines(path):
    p = Path(path or PATH)
    return p.read_text(encoding="utf-8").splitlines() if p.exists() else []


def names(path=None):
    return sorted({norm(ln) for ln in _lines(path) if norm(ln)})


def add(tk, path=None):
    tk = norm(tk)
    if not TICKER.match(tk):
        raise ValueError("not a ticker: %r" % tk)
    lines = _lines(path)
    if tk not in {norm(ln) for ln in lines}:
        fileio.write_text(Path(path or PATH), "\n".join(lines + [tk]) + "\n")
    return names(path)


def remove(tk, path=None):
    tk = norm(tk)
    lines = _lines(path)
    kept = [ln for ln in lines if norm(ln) != tk]
    if len(kept) != len(lines):
        fileio.write_text(Path(path or PATH), "\n".join(kept) + ("\n" if kept else ""))
    return names(path)


def _selftest():
    import tempfile
    fails = []
    p = Path(tempfile.mkdtemp(prefix="orchard-watch-")) / "watchlist.txt"
    p.write_text("# my names\nAAPL\nbrk.b  # berkshire\n\nMSFT\n", encoding="utf-8")
    if names(p) != ["AAPL", "BRK-B", "MSFT"]:
        fails.append("read: upper case, a dot as a dash, comments and blanks skipped: %s" % names(p))
    if add("nvda", p) != ["AAPL", "BRK-B", "MSFT", "NVDA"] or "# my names" not in p.read_text(encoding="utf-8"):
        fails.append("add: the name in its form, the comments kept")
    before = p.read_text(encoding="utf-8")
    add("BRK.B", p)
    if p.read_text(encoding="utf-8") != before:
        fails.append("add of a name already there (another spelling) rewrites nothing")
    if remove("brk-b", p) != ["AAPL", "MSFT", "NVDA"] or "berkshire" in p.read_text(encoding="utf-8"):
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
