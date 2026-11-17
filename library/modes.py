"""WHAT A PROGRAM IS ASKED TO DO. What it is in the world: the words a person or a starter typed after a program's name. A program does one
thing per start - its mode - and each mode takes its own options. The fact is known at the start, whole, before anything is done: so the
program reads it first, through its one table of modes, and starts nothing on a reading that is not a sentence of its words.

A PROGRAM RUNS ONLY WHEN ASKED TO RUN: the real run is a word of the table like every other, never the absence of one. A word the table
does not know - a mangled flag, a stray character, an option of another mode - is refused, named; so is no mode, or two. Before this, each
program tested `"--x" in sys.argv` mode by mode and fell through to its real run when none matched: any unknown argument started it.

A table is {mode: {option: kind}}. A kind is None (a flag), int or str (an option followed by its value), or a tuple of words (a value that
is one of them). An option named "<name>" is a word in its place that does not begin with "-" (required); "[name]" the same, may be left out.

  read(argv, table)          (mode, {option: value}) - flags True, positionals under their bare name; raises Refused naming the word
  write(mode, opts, table)   the words that read back to (mode, opts) - a program starting itself again says its own sentence
  asked(argv, table, prog)   read, or the refusal said on stderr and exit 2, nothing started
  usage(table)               the table as one line a person reads

Run: python modes.py (rigs)."""
import sys
import env  # noqa: E402,F401                        # where this process stands: where its starter named it, else a session's own (env.stand_as)


class Refused(ValueError):
    """The words read are not a sentence of the program's table; its text names the word."""


def _slot(name):
    return name[:1] in "<["


def _bare(name):
    return name[1:-1] if _slot(name) else name


def _value(name, kind, word):
    if word is None or word.startswith("-"):
        raise Refused("%s needs a value after it" % name)
    if kind is int:
        if not word.isdigit():
            raise Refused("%s takes a whole number, not %r" % (name, word))
        return int(word)
    if isinstance(kind, tuple):
        if word not in kind:
            raise Refused("%s takes one of %s, not %r" % (name, " | ".join(kind), word))
        return word
    return word


def read(argv, table):
    """THE ONE READING: argv (the words after the program's name) -> (mode, {option: value}), or Refused naming the word that is not one of the
    table's. Exactly one mode word; every other word an option of that mode, its value, or the mode's next positional."""
    named = [a for a in argv if a in table]
    if not named:
        raise Refused(("%r is not a word it knows" % argv[0]) if argv else "no mode was named")
    if len(named) > 1:
        raise Refused("two modes were named (%s); one start does one thing" % ", ".join(named))
    mode = named[0]
    spec = table[mode]
    slots = [k for k in spec if _slot(k)]
    got, at, seen_mode = {}, 0, False
    words = list(argv)
    while at < len(words):
        w = words[at]
        at += 1
        if w == mode and not seen_mode:
            seen_mode = True
            continue
        if w in spec and not _slot(w):
            if w in got:
                raise Refused("%s was said twice" % w)
            if spec[w] is None:
                got[w] = True
            else:
                got[w] = _value(w, spec[w], words[at] if at < len(words) else None)
                at += 1
            continue
        if w.startswith("-"):
            raise Refused("%r is not a word %s knows" % (w, mode))
        free = [s for s in slots if _bare(s) not in got]
        if not free:
            raise Refused("%r is not a word %s knows" % (w, mode))
        got[_bare(free[0])] = _value(_bare(free[0]), spec[free[0]], w)
    missing = [_bare(s) for s in slots if s.startswith("<") and _bare(s) not in got]
    if missing:
        raise Refused("%s needs its %s" % (mode, missing[0]))
    return mode, got


def write(mode, opts, table):
    """The words that read back to (mode, opts): the mode, its positionals in their order, then its options."""
    spec = table[mode]
    out = [mode]
    for k in spec:
        if _slot(k) and _bare(k) in opts:
            out.append(str(opts[_bare(k)]))
    for k in spec:
        if not _slot(k) and k in opts:
            out += [k] if spec[k] is None else [k, str(opts[k])]
    return out


def usage(table):
    """Each mode with its options, as a person reads them: '--run [--port N]  |  --selftest'."""
    def said(k, kind):
        if _slot(k):
            return k
        if kind is None:
            return "[%s]" % k
        return "[%s %s]" % (k, "N" if kind is int else "|".join(kind) if isinstance(kind, tuple) else "X")
    return "  |  ".join(" ".join([m] + [said(k, v) for k, v in spec.items()]) for m, spec in table.items())


def asked(argv, table, prog):
    """What the program is asked to do; a reading that is not a sentence of its words is said on stderr and the program exits 2 - nothing started."""
    try:
        return read(argv, table)
    except Refused as r:
        print("%s: refused, nothing started: %s. The words it knows: %s" % (prog, r, usage(table)), file=sys.stderr, flush=True)
        raise SystemExit(2)


def _selftest():
    ok = True

    def chk(name, cond, note=""):
        nonlocal ok
        ok &= bool(cond)
        print(("PASS " if cond else "FAIL ") + name + ("" if cond else " - %r" % (note,)))

    def refused(argv, table):
        try:
            return "read %r" % (read(argv, table),)
        except Refused as r:
            return str(r)
    T = {"--run": {"--port": int, "--quiet": None}, "--check": {}, "--set": {"<path>": str}, "--follow": {"[host]": str},
         "--look": {"<which>": ("paper", "live")}, "--serve": {"[port]": int, "--front": int}}
    chk("the real run is a word: read with its options, flags True, values typed", read(["--run", "--port", "8701", "--quiet"], T) == ("--run", {"--port": 8701, "--quiet": True}))
    chk("...and alone, with no option", read(["--run"], T) == ("--run", {}))
    chk("AN ARGUMENT IT DOES NOT KNOW IS REFUSED, NAMED: alone, beside the run, a mangled flag, a stray character",
        "'--bogus' is not a word" in refused(["--bogus"], T) and "'--bogus' is not a word --run knows" in refused(["--run", "--bogus"], T)
        and "'--rnu'" in refused(["--rnu"], T) and "'x' is not a word --run knows" in refused(["--run", "x"], T) and "'-'" in refused(["--run", "-"], T))
    chk("no mode is refused: the run is never the absence of a word", refused([], T) == "no mode was named")
    chk("two modes are refused", "two modes" in refused(["--run", "--check"], T))
    chk("an option of another mode is refused", "'--port' is not a word --check knows" in refused(["--check", "--port", "1"], T))
    chk("a value missing, mistyped or not one of its words is refused; an option said twice is refused",
        "needs a value" in refused(["--run", "--port"], T) and "whole number" in refused(["--run", "--port", "x"], T)
        and "needs a value" in refused(["--run", "--port", "--quiet"], T) and "one of paper | live" in refused(["--look", "demo"], T)
        and "said twice" in refused(["--run", "--quiet", "--quiet"], T))
    chk("a positional in its place: required, may be left out, anywhere around the mode; one too many is refused",
        read(["--set", "none"], T) == ("--set", {"path": "none"}) and "needs its path" in refused(["--set"], T)
        and read(["--follow"], T) == ("--follow", {}) and read(["--follow", "h"], T) == ("--follow", {"host": "h"})
        and read(["8770", "--serve", "--front", "8771"], T) == ("--serve", {"port": 8770, "--front": 8771})
        and "'8772' is not a word --serve knows" in refused(["8770", "--serve", "8772"], T) and read(["--look", "live"], T) == ("--look", {"which": "live"}))
    cases = [("--run", {"--port": 8701, "--quiet": True}), ("--set", {"path": "a b"}), ("--serve", {"port": 8770, "--front": 1}), ("--follow", {}), ("--look", {"which": "paper"})]
    chk("WRITE READS BACK: a program saying its own sentence again reads the same mode and options", all(read(write(m, o, T), T) == (m, o) for m, o in cases),
        [(write(m, o, T), read(write(m, o, T), T)) for m, o in cases])
    # THE FALL-THROUGH, reproduced in a stand-in: the reading every program had - each mode tested by `in`, the real run when none matched.
    old = lambda argv: next((m for m in T if m in argv), "--run")
    chk("THE OLD READING FELL THROUGH TO THE RUN: an unknown word, a mangled flag and nothing at all each started it; the one reading refuses each",
        old(["--bogus"]) == old(["--rnu"]) == old([]) == "--run" and all(not refused(a, T).startswith("read") for a in (["--bogus"], ["--rnu"], [])))
    import io
    import contextlib
    err = io.StringIO()
    with contextlib.redirect_stderr(err):
        try:
            asked(["--rnu"], T, "prog.py")
            code = None
        except SystemExit as ex:
            code = ex.code
    chk("asked: the refusal said on stderr with the words it knows, exit 2", code == 2 and "prog.py: refused, nothing started: '--rnu'" in err.getvalue() and "--run [--port N] [--quiet]" in err.getvalue(), (code, err.getvalue()))
    print("RESULT:", "ALL PASS" if ok else "FAILURES")
    return ok


if __name__ == "__main__":
    raise SystemExit(0 if _selftest() else 1)
