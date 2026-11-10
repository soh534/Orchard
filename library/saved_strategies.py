"""YOUR SAVED STRATEGIES (2026-10-15) - saved_strategies_5.json in a person's own repository (paths.STRATEGIES, paths.DATA_HOME); one reader and one writer. A
saved strategy is a recipe that rebuilds itself on any chart: its buy and sell lines, each row naming its line by what it computes (a spec:
an indicator's, or the candle's part on its security and candles - close~s/1D - and where it is read: at one moment - its offset or at entry - or the highest / lowest of its last n or since entry), each line's execution and a sell line's share, the unclear minute, costs, where it lives (on), and the indicators its
rows read as the page defines them (each beside its spec - the one identity: adding the recipe reuses a chip on the chart that computes the
same line). A name is one strategy: saving under a name replaces it. The file is written whole (fileio) and reaches GitHub when it is
committed by the machine as it changes (app/backup.py). The live server reads and writes it there; a dev server and a test server (the suite's, the gate's) each work on a copy of their own (2026-11-05).

  every(path=None)               {name: recipe}, in name order
  save(name, recipe, path=None)  -> all
  delete(name, path=None)        -> all

Run: python saved_strategies.py"""
import json
import sys
from pathlib import Path

import fileio
import lines
import paths

PATH = paths.STRATEGIES


def _path(path):
    return Path(path) if path is not None else PATH


def _name(name):
    n = (name or "").strip()
    if not n or len(n) > 80:
        raise ValueError("a saved strategy is named: 1 to 80 characters (got %r)" % name)
    return n


def every(path=None):
    p = _path(path)
    got = fileio.read_json(p) if p.exists() else {}
    if not isinstance(got, dict):
        raise ValueError("%s is not a list of named strategies" % p)
    return {k: got[k] for k in sorted(got, key=str.casefold)}


def served(path=None):
    """What the page reads: every saved strategy with its lines as the menus name them now (lines.in_names); the store keeps what was saved."""
    import lines as _lines
    return _lines.in_names(every(path))


def save(name, recipe, path=None):
    n = _name(name)
    rule = recipe.get("rule") if isinstance(recipe, dict) else None
    if not isinstance(rule, dict) or not isinstance(rule.get("buy"), list) or not isinstance(rule.get("sell"), list):
        raise ValueError("a saved strategy is a recipe with buy and sell lines: %r" % (recipe,))
    with fileio.folder_lock(_path(path)):                     # ONE WRITER AT A TIME (2026-11-10): live and the dev server save to the one list
        gone = lines.unknown_names(recipe)
        if gone:
            raise ValueError("%s names a saved line that does not exist: %s" % (n, ", ".join(gone)))   # the construction holds no name that resolves to nothing
        got = every(path)
        got[n] = recipe
        fileio.write_json(_path(path), {k: got[k] for k in sorted(got, key=str.casefold)}, indent=1)
    return every(path)


def delete(name, path=None):
    n = _name(name)
    with fileio.folder_lock(_path(path)):
        got = every(path)
        if n not in got:
            raise ValueError("no saved strategy named %r" % n)
        lines.refuse_if_named("strategy", n, "the saved strategy %r" % n)
        del got[n]
        fileio.write_json(_path(path), got, indent=1)
    return every(path)


def _selftest():
    import tempfile
    fails = []

    def chk(name, cond, note=""):
        print(("PASS  " if cond else "FAIL  ") + name + ("" if cond else "  " + str(note)))
        if not cond:
            fails.append(name)
    p = Path(tempfile.mkdtemp(prefix="orchard-saved-")) / "strategies.json"
    R = {"rule": {"buy": [{"when": None, "while": [{"src": "rsi:2~s/1D", "what": "below", "obj": {"num": 5}}]}], "sell": []}, "exec": {"entry": "next_open"},
         "indicators": [{"spec": "rsi:2~s/1D", "def": {"key": "rsi", "period": 2, "sres": "1D"}}]}
    chk("nothing saved: none", every(p) == {})
    save("rsi2", R, p); save("Alpha", dict(R, exec={"entry": "resting"}), p); save("beta", R, p)
    chk("saved in name order, case aside: Alpha, beta, rsi2 - each recipe as given", list(every(p)) == ["Alpha", "beta", "rsi2"] and every(p)["rsi2"] == R and every(p)["Alpha"]["exec"] == {"entry": "resting"})
    save("rsi2", dict(R, exec={"entry": "resting"}), p)
    chk("a name is one strategy: saving under it again replaces it", list(every(p)) == ["Alpha", "beta", "rsi2"] and every(p)["rsi2"]["exec"] == {"entry": "resting"})
    delete("beta", p)
    chk("deleted: gone from the file", list(every(p)) == ["Alpha", "rsi2"])
    bad = []
    for fn in (lambda: save("", R, p), lambda: save("x" * 81, R, p), lambda: save("x", {"rule": {"buy": []}}, p), lambda: delete("nope", p)):
        try:
            fn()
        except ValueError as e:
            bad.append(str(e))
    chk("loud: no name, a name too long, a recipe without its sell lines, deleting a name never saved", len(bad) == 4, bad)
    print("RESULT:", "ALL PASS" if not fails else "%d FAIL" % len(fails))
    return not fails


if __name__ == "__main__":
    sys.exit(0 if _selftest() else 1)
