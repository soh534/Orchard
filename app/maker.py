"""THE MACHINE MAKES WHAT A CHANGED WORLD MAKES NEW, BEFORE ANYONE ASKS (2026-11-06: trees made by the machine at a birth and again
when an official record lands on a birth's candle, never by whoever asks first - a world that stands gets its derivations first).

What it is in the world: a lifelong clustering's table gains a period at each birth (one tree, 5.5 s on the S&P with its macro funds), and its
period is made again when the candle at a birth gets its official record; its lines are kept by the candles that are final, so every
restatement of a member makes all of them new (31 MB, rewritten six times on 2026-11-06 by whoever asked next). Each round, the tables and the
lines the saved work reads - every saved strategy over a lifelong clustering, through the same function its run reads them by
(strategy._lineage_universe) - are asked here: kept and unmoved, a look; moved, made and kept, so the server's next ask reads them made.
In the background as every process stands (env.stand_as); a round's own memo makes an unmoved world cost a look.

  python app/maker.py --loop       the supervisor's child: a round each ROUND_S seconds
  python app/maker.py --once       one round now, said
  python app/maker.py --selftest   a hand world: a birth passes, the round makes its period, an ask after it makes nothing
"""
import json
import os
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "library"))
import env  # noqa: F401                                # where this process stands: the background (env.stand_as)

ROUND_S = 60.0                                          # seconds between two rounds: a birth or an official record is made within a minute of the world taking it
RELOAD_EXIT = 3                                         # the code changed: the supervisor starts it again


def what_saved_work_reads(saved=None):
    """[(grouping, averaging)] the saved strategies read lifelong clusters by, each once - through strategy._lineage_universe, the function a run reads them by."""
    import paths
    import strategy as S
    if saved is None:
        saved = json.loads(Path(paths.STRATEGIES).read_text(encoding="utf-8")) if Path(paths.STRATEGIES).exists() else {}
    out, seen = [], set()
    for rec in saved.values():
        spec = str(rec.get("spec") or "")
        if not spec.startswith("rule:"):
            continue
        rule = S._rule_of({"spec": spec, "res": "1D"})
        if "lineages" not in (rule.get("universe") or {}):
            continue
        g, avg = S._lineage_universe(rule)
        k = json.dumps([g, avg], sort_keys=True, default=str)
        if k not in seen:
            seen.add(k)
            out.append((g, avg))
    return out


def one_round(reads, log=print):
    """Each grouping's table and each averaging's lines, asked: made where the world moved them, read where it did not. -> what was made, said."""
    import lineage as L
    made = []
    for g, avg in reads:
        t0 = time.time()
        built = [0]
        was = L._tree

        def counting(g_, birth_):
            built[0] += 1                                # a period's tree computed: what a birth, or a moved candle before one, makes
            return was(g_, birth_)
        L._tree = counting
        try:
            L.table(g)
            L.lines(g, avg)
        finally:
            L._tree = was
        secs = time.time() - t0
        if built[0] or secs >= 1.0:
            made.append("%s %s: %s in %.1f s" % (g.get("set"), avg, "%d trees made" % built[0] if built[0] else "the lines made", secs))
    for line in made:
        log(line)
    return made


def loop():
    import procs
    sup = os.environ.get("ORCHARD_SUP_PID")
    born = procs.head(HERE.parent)
    while True:
        if sup and sup.isdigit() and not procs.pid_alive(int(sup)):
            os._exit(0)                                  # the supervisor gone: nothing lingers
        if procs.head(HERE.parent) != born:
            os._exit(RELOAD_EXIT)                        # the code changed: the supervisor starts it again
        try:
            one_round(what_saved_work_reads(), log=lambda line: print(time.strftime("%Y-%m-%d %H:%M:%S ") + line, flush=True))
        except Exception as ex:                          # a round that cannot be made is said and tried again next round: an ask meets the same refusal in its own words
            print(time.strftime("%Y-%m-%d %H:%M:%S ") + "a round failed: %s: %s" % (type(ex).__name__, str(ex)[:300]), flush=True)
        time.sleep(ROUND_S)


def _selftest():
    import tempfile
    import numpy as np
    import lineage as L
    fails = []

    def chk(name, cond, note=""):
        print(("PASS  " if cond else "FAIL  ") + name + ("" if cond else "  " + str(note)))
        if not cond:
            fails.append(name)
    U = 1_000_000_000 * 86400
    st = np.arange(8, dtype=np.int64) * U
    en = st + U
    mk = lambda key, circles: {"key": key, "root": {"id": "r", "atoms": [], "children": [{"id": "r.%d" % i, "atoms": list(m_), "children": [], "topdv": m_[0]} for i, m_ in enumerate(circles)]}}
    trees = {int(en[1]): mk("k1", [["A", "B", "C"], ["D", "E"]]), int(en[4]): mk("k2", [["A", "B", "C"], ["D", "E"]]), int(en[6]): mk("k3", [["A", "B"], ["C", "D", "E"]]), int(en[7]): mk("k4", [["A", "B"], ["C", "D", "E"]])}
    names = ["A", "B", "C", "D", "E"]
    Cx = np.array([[10, 11, 12, 13, 14, 15, 16, 17], [20, 20, 22, 22, 24, 24, 26, 26], [30, 33, 30, 33, 30, 33, 30, 33], [5, 6, 5, 6, 5, 6, 5, 6], [8, 8, 9, 9, 8, 8, 9, 9]], dtype=float)
    saved = (L.TREES, L.BIRTHS, L.CELLS, L.TABLE_DIR, L.VERSION)
    td = Path(tempfile.mkdtemp(prefix="orchard-maker-"))
    built = [0]
    was_build = L._tree

    def counting(g_, birth_):
        built[0] += 1
        return was_build(g_, birth_)
    try:
        L.TREES = lambda birth: trees.get(int(birth))
        L.CELLS = lambda ids, size, a, b, parts: (st, en, Cx[[names.index(t) for t in ids]].copy(), Cx[[names.index(t) for t in ids]].copy(), list(ids))
        L.TABLE_DIR = td
        L.BIRTHS = [int(en[1]), int(en[4])]
        L.VERSION = lambda: "two births"
        reads = [({"g": "cluster", "set": "sp500", "window": "all", "res": "1D", "cadence": "1W"}, "rebal")]
        L._TABLES.clear(); L._LINES.clear()
        made = one_round(reads, log=lambda *_: None)
        chk("A ROUND MAKES WHAT SAVED WORK READS: the table and the lines of each grouping the saved strategies trade, kept", made and L._path_of(L.check(reads[0][0])).exists(), made)
        L._tree = counting
        L._TABLES.clear(); L._LINES.clear()                # another process: only what was kept
        L.table(reads[0][0]); L.lines(*reads[0])
        chk("...and the server's ask after it makes nothing", built[0] == 0, built[0])
        L.BIRTHS = [int(en[1]), int(en[4]), int(en[6])]   # A BIRTH PASSES
        L.VERSION = lambda: "three births"
        L._tree = was_build
        L._TABLES.clear(); L._LINES.clear()
        made = one_round(reads, log=lambda *_: None)
        T = L.table(reads[0][0])
        chk("A BIRTH PASSES: the next round makes its period (three periods now) - the machine first", any("trees made" in m_ for m_ in made) and len(T["births"]) == 3, (made, T["births"]))
        L._tree = counting
        built[0] = 0
        L._TABLES.clear(); L._LINES.clear()
        T2 = L.table(reads[0][0]); L.lines(*reads[0])
        chk("...and whoever asks after it makes no tree: the period was made before the ask", built[0] == 0 and len(T2["births"]) == 3, built[0])
        L._tree = was_build
        L._TABLES.clear(); L._LINES.clear()
        quiet = one_round(reads, log=lambda *_: None)
        chk("A ROUND IN A WORLD THAT DID NOT MOVE MAKES NOTHING", not quiet, quiet)
        L.BIRTHS = [int(en[1]), int(en[4]), int(en[6]), int(en[7])]   # the control: a birth with no round after it
        L.VERSION = lambda: "four births"
        L._tree = counting
        built[0] = 0
        L._TABLES.clear(); L._LINES.clear()
        L.table(reads[0][0])
        chk("...the control: a birth with no round after it, the ask itself makes the tree", built[0] == 1, built[0])
    finally:
        L._tree = was_build
        L.TREES, L.BIRTHS, L.CELLS, L.TABLE_DIR, L.VERSION = saved
        L._TABLES.clear(); L._LINES.clear()
    print("RESULT:", "ALL PASS" if not fails else "%d FAIL" % len(fails))
    return not fails


if __name__ == "__main__":
    if "--selftest" in sys.argv:
        sys.exit(0 if _selftest() else 1)
    if "--once" in sys.argv:
        one_round(what_saved_work_reads())
        sys.exit(0)
    if "--loop" in sys.argv:
        loop()
