"""THE MACHINE MAKES WHAT A CHANGED WORLD MAKES NEW, BEFORE ANYONE ASKS (2026-11-06: trees made by the machine at a birth and again
when an official record lands on a birth's candle, never by whoever asks first - a world that stands gets its derivations first).

What it is in the world: a lifelong clustering's table gains a period at each birth (one tree, 5.5 s on the S&P with its macro funds), and its
period is made again when the candle at a birth gets its official record; its lines are kept by the candles that are final, so every
restatement of a member makes all of them new (31 MB, rewritten six times on 2026-11-06 by whoever asked next). Each round, the tables and the
lines the saved work reads - every saved strategy over a lifelong clustering, through the same function its run reads them by
(strategy._lineage_universe) - are asked here: kept and unmoved, a look; moved, made and kept, so the server's next ask reads them made.
Where the supervisor names the machine's own work, below normal (env.stand_as); a round's own memo makes an unmoved world cost a look.

THE TREES THE USER'S PAGE OPENS ON (2026-11-07: the tree at a candle that had just ended took 10.9 s and 12.6 s on the screen, at
14:02 - the map asked it first): each round, the structures the page opens on - the /world and tree-scored /gderive asks of each browser's
newest page open (serve's opens.json), or, until the page has opened since the server kept them, the /world asks of the last hour (the ask
record) - are made at now: a structure's tree is the one of the last candle ended by its moment, so a candle that ended, or a close the
official record changed, is made here within a round, and an unmoved one is a look.

A BACKTEST IS NOT MADE HERE (2027-01-02): a strategy's run is made when someone asks for it, kept by what it read, and read as kept while that
has not moved (strategy.served) - whoever asks is its one maker.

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
import env  # noqa: F401                                # where this process stands: where its starter named it (env.stand_as)
import asker                                            # noqa: E402  (library/asker.py: who asks)
import fileio                                           # noqa: E402  (library/fileio.py: a file another process replaces whole, read the one way)

ROUND_S = 60.0                                          # seconds between two rounds: a birth or an official record is made within a minute of the world taking it
RELOAD_EXIT = 3                                         # the code changed: the supervisor starts it again


def what_saved_work_reads(saved=None):
    """[(grouping, averaging)] the saved strategies on the list - the user's and the machine's (WHO MADE A SAVED STRATEGY) - read lifelong clusters by, each once - through strategy._lineage_universe, the function a run reads them by."""
    import saved_strategies as SS
    import strategy as S
    if saved is None:
        saved = SS.every()                                        # the one accessor of the list: none saved is {}; a file that cannot be read fails the round, said
    out, seen = [], set()
    for rec in saved.values():
        spec = rec["spec"]                                         # a saved strategy carries its spec (saved_strategies)
        rule = S._rule_of({"spec": spec, "res": "1D"})
        if "lineages" not in (rule.get("universe") or {}):
            continue
        g, avg = S._lineage_universe(rule)
        k = json.dumps([g, avg], sort_keys=True, default=str)
        if k not in seen:
            seen.add(k)
            out.append((g, avg))
    return out


_WORLD_READS = ("set", "floor", "res", "win", "eth", "cad")   # the values of a /world ask a structure is read from (what_the_page_opens_on)


def what_the_page_opens_on(now_s=None):
    """[(set, floor, res, win, eth, cad)]: the structures the user's page opens on, each once - the /world and tree-scored /gderive asks of each
    browser's newest open (opens.json), else the /world asks of the hour before now_s (logs/asks.jsonl). The moment an ask named is left off."""
    import paths
    from urllib.parse import urlsplit, parse_qs
    now_s = time.time() if now_s is None else now_s
    try:
        opens = fileio.read_json(paths.STATE / "opens.json")      # ABSENT AND UNREADABLE ARE TWO FACTS (2026-11-10, as af3aeaa made them): read the one way, a replace met mid-read tried again
    except FileNotFoundError:
        opens = {}                                                # the page has not opened since the server kept its opens: the hour's asks stand in; unreadable fails the round, said
    paths_ = [p for o in opens.values() for p in o.get("asks", [])]
    if not any(p.startswith("/world?") or p.startswith("/gderive?") for p in paths_):
        paths_ = []
        try:
            text = fileio.read_text(paths.STATE / "logs" / "asks.jsonl")
        except FileNotFoundError:
            text = ""                                             # no ask recorded yet
        if text:
            for line in text.splitlines():
                try:
                    d = json.loads(line)
                except ValueError:
                    continue
                if "shortened" not in d or set(d["shortened"]) & set(_WORLD_READS):   # a line that does not say which of its values are whole (one written before 2026-12-16, cut at 200 characters), or one whose value read here is shortened, names no structure
                    continue
                if now_s - 3600 <= d["at"] <= now_s and d["route"] == "/world" and d.get("for") == asker.OWN:   # a device's asks are made when it asks them, never ahead (asking)
                    paths_.append(d["path"])
    out = []
    for p in paths_:
        u = urlsplit(p)
        q = {k: v[0] for k, v in parse_qs(u.query).items()}
        if u.path == "/world":
            res, win = q.get("res"), q.get("win")
        elif u.path == "/gderive" and q.get("kind") in ("tree", "own"):
            res, win = q.get("sres"), q.get("swin")
        else:
            continue
        if not res or not win:
            continue
        s = (q.get("set") or "world", float(q.get("floor") or 50_000_000), res, win, q.get("eth") or "0", q.get("cad") or None)
        if s not in out:
            out.append(s)
    return out


def make_trees(structs, log=print, now_ns=None):
    """Each structure's tree at now (comove.world_tree, kept on disk where the server reads it): made where a candle ended or a close changed, a look where nothing did. -> what was made, said."""
    import comove as C
    import exchange_time as XT
    now_ns = XT.now_ns() if now_ns is None else now_ns
    made = []
    for kind, floor, res, win, eth, cad in structs:
        t0 = time.time()
        S = C.Struct(kind, floor, res, win, now_ns, eth, cad=cad)
        tree = C.world_tree(S)
        if time.time() - t0 >= 1.0:
            made.append("the tree of %s over %s of %s at %s: made in %.1f s (its build %s ms)" % (kind, win, res, XT.wall(S.end)[:16], time.time() - t0, tree.get("ms")))
    for line in made:
        log(line)
    return made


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


def the_round(log=print):
    """WHAT ONE ROUND MAKES: the tables and the lines the saved work reads, then the trees the user's page opens on - nothing else."""
    one_round(what_saved_work_reads(), log=log)
    make_trees(what_the_page_opens_on(), log=log)


def loop():
    import procs
    sup = procs.starter(os.environ.get("ORCHARD_SUP_PID"))   # the supervisor that started this process, read once at its start
    born = procs.head(HERE.parent)
    while True:
        if sup is not None and not procs.running(sup):
            os._exit(0)                                  # the supervisor gone: nothing lingers
        if procs.head(HERE.parent) != born:
            os._exit(RELOAD_EXIT)                        # the code changed: the supervisor starts it again
        say = lambda line: print(time.strftime("%Y-%m-%d %H:%M:%S ") + line, flush=True)
        loop_round(say)
        time.sleep(ROUND_S)


def loop_round(say, round_=None):
    """One round of the loop, its outcome said (rounds.said): a round that cannot be made is said and tried again next round (an ask meets
    the same refusal in its own words), and is the loop's word at once - the supervisor's alert 'maker failing' until a round passes."""
    import rounds
    try:
        if round_ is not None:
            round_()
        else:
            the_round(say)
    except Exception as ex:
        import traceback
        at = traceback.extract_tb(ex.__traceback__)[-1]                  # the innermost frame: where it rose, in the error's own words
        why = "%s: %s - at %s:%d in %s" % (type(ex).__name__, " ".join(str(ex)[:300].split()), os.path.basename(at.filename), at.lineno, at.name)
        say("a round failed: %s" % why)
        rounds.said("maker", why)
        return False
    rounds.said("maker", None)
    return True


def _rig_trees(chk):
    """THE TREES THE USER'S PAGE OPENS ON, on hand files: which structures (the page opens, else the /world asks of the last hour), and a round making
    each at now - made once where none was kept, a look the round after."""
    import scratch
    import comove as C
    import paths
    was = (paths.STATE, C.Struct, C.world_tree)
    home = Path(scratch.folder(prefix="orchard-maker-trees-"))
    (home / "logs").mkdir()
    now = 1_800_000_000.0
    try:
        paths.STATE = home
        rec = [{"at": now - 600, "route": "/world", "path": "/world?set=sp500macro&win=all&res=1D&b=1794027600000&prev=1793854800000", "shortened": []},
               {"at": now - 300, "route": "/world", "path": "/world?set=sp500macro&win=all&res=1D&b=1794027660000", "shortened": []},
               {"at": now - 7200, "route": "/world", "path": "/world?set=world&win=1Y&res=1D&b=1", "shortened": []},
               {"at": now - 200, "route": "/derive", "path": "/derive?name=return&set=sp500&b=1&win=-1&res=1D", "shortened": []},
               {"at": now - 150, "route": "/world", "path": "/world?set=group%3Aabcdef...#0123456789ab&win=all&res=1D&b=1", "shortened": ["set"]},   # its set not whole in the record: no structure
               {"at": now - 100, "path": "/world?set=sp500&win=1M&res=1D&b=1"}]                                                                   # a line of the record's old shape: not read
        rec = [dict(d, **{"for": asker.OWN}) for d in rec] + [dict(rec[0], path="/world?set=sp500&win=3M&res=1D&b=1", **{"for": asker.SIGNED_IN})]   # the last a device's: made when it asks, never ahead
        (home / "logs" / "asks.jsonl").write_text("\n".join(json.dumps(d) for d in rec) + "\n", encoding="utf-8")
        from_record = what_the_page_opens_on(now)
        (home / "opens.json").write_text(json.dumps({"laptop": {"life": "a", "at": now, "asks": [
            "/window?set=sp500", "/world?set=sp500&win=6M&res=1D&b=1&prev=2", "/gderive?name=return&kind=tree&swin=all&sres=1D&sb=1&b=1&win=-1&set=sp500macro&res=1D",
            "/gderive?name=marketcap&kind=sector&swin=1&sres=1D&sb=1&b=1&win=-1&set=sp500&res=1D", "/derive?name=beta&set=sp500&b=1&win=-126&res=1D"]}}), encoding="utf-8")
        from_opens = what_the_page_opens_on(now)
        chk("THE TREES THE USER'S PAGE OPENS ON (2026-11-07, the tree at a candle just ended took 12.6 s on the screen): from the page opens - its /world and tree-scored "
            "/gderive asks, the moment left off, each once (a sector score and a measure are no tree); with no open kept yet, the /world asks of the last hour alone - "
            "never one whose value read here the record shortened, nor a line that does not say (2026-12-16)",
            from_opens == [("sp500", 50_000_000.0, "1D", "6M", "0", None), ("sp500macro", 50_000_000.0, "1D", "all", "0", None)]
            and from_record == [("sp500macro", 50_000_000.0, "1D", "all", "0", None)], (from_opens, from_record))
        import threading
        good = fileio.read_json(home / "opens.json")
        stop, wrote = threading.Event(), [0]

        def _writer():                                    # the serving program keeps the page's opens: the file replaced whole, again and again (fileio, as serve writes it)
            while not stop.is_set():
                fileio.write_json(home / "opens.json", good)
                wrote[0] += 1
        w = threading.Thread(target=_writer, daemon=True)
        w.start()
        reads, other, threw, t_end = 0, [], [], time.time() + 3.0
        while time.time() < t_end:
            try:
                got = what_the_page_opens_on(now)
                reads += 1
                if got != from_opens:
                    other.append(got)
            except Exception as ex:
                threw.append("%s: %s" % (type(ex).__name__, ex))
        stop.set()
        w.join()
        chk("A READER BESIDE A WRITER (2026-11-10: on Windows a whole-file replace and a read refuse each other for milliseconds): the opens read while the server "
            "replaces them, again and again - every read the page's structures, never the hour's asks in their place, never a refusal",
            reads > 20 and wrote[0] > 20 and not other and not threw, "%d reads beside %d replaces: %d read otherwise %s, %d threw %s" % (reads, wrote[0], len(other), other[:1], len(threw), threw[:1]))
        (home / "opens.json").write_text('{"laptop": {"asks": ["/world?set=sp5', encoding="utf-8")
        try:
            said = ("read", what_the_page_opens_on(now))
        except ValueError as ex:
            said = ("refused", str(ex))
        fileio.write_json(home / "opens.json", good)
        chk("...ABSENT AND UNREADABLE ARE TWO FACTS: opens that cannot be read fail the round, said - never read as no page open, the hour's asks in their place",
            said[0] == "refused", said)
        asked, kept = [], set()

        class _S:
            def __init__(self, kind, floor, res, win, b, eth, cad=None):
                self.key, self.end = (kind, floor, res, win, eth, cad), b
                asked.append((self.key, b))

        def _tree(S):
            if S.key not in kept:
                time.sleep(1.0)                          # a build: what an ask after a candle's end would otherwise wait for
                kept.add(S.key)
            return {"ms": 1000}
        C.Struct, C.world_tree = _S, _tree
        first = make_trees(from_opens, log=lambda *_: None, now_ns=123)
        second = make_trees(from_opens, log=lambda *_: None, now_ns=123)
        chk("...A ROUND MAKES EACH OF THEM AT NOW, kept where the server reads it: made where none was kept, a look the round after",
            len(first) == 2 and second == [] and [b for _k, b in asked] == [123] * 4 and len(kept) == 2, (first, second, asked))
    finally:
        paths.STATE, C.Struct, C.world_tree = was


def _rig_no_run(chk):
    """A ROUND MAKES NO RUN AND NO BOOK, on a hand page and hand saved work: the page open holds a rule on a chart and the Strategy pane, the list
    a strategy over a universe and one over a lifelong clustering; the loop's whole round, its trees and its tables counted by hand, every door
    of a run and of a book watched."""
    import scratch
    import comove as C
    import lineage as L
    import paths
    import saved_strategies as SS
    import strategy as S
    was = (paths.STATE, C.Struct, C.world_tree, L.table, L.lines, SS.every, S._rule_of, S._keyed_run, S.book_fills)
    home = Path(scratch.folder(prefix="orchard-maker-runs-"))
    trees, tables, runs, said = [], [], [], []
    clustering = {"g": "cluster", "set": "sp500", "window": "all", "res": "1D", "cadence": "1W"}
    rules = {"over a universe": {"universe": {"kind": "sp500"}}, "over a clustering": {"universe": {"lineages": clustering, "avg": "rebal"}}}

    class _S:
        def __init__(self, kind, floor, res, win, b, eth, cad=None):
            self.end = b
            trees.append((kind, win))
    try:
        paths.STATE = home
        (home / "opens.json").write_text(json.dumps({"laptop": {"life": "a", "at": 1, "asks": [
            "/world?set=sp500&win=6M&res=1D&b=1&prev=2", "/backtest?strategy=signal&t0=1&t1=2&res=1D&ticker=X&spec=R&view=chart&job=j-1",
            "/backtest?strategy=signal&t0=5&t1=9&res=1D&ticker=X&spec=R&job=j-2"]}}), encoding="utf-8")
        C.Struct, C.world_tree = _S, lambda S_: {"ms": 0}
        L.table, L.lines = (lambda g: tables.append("table")), (lambda g, avg: tables.append("lines"))
        SS.every = lambda path=None: {n: {"spec": n, "universe": r["universe"]} for n, r in rules.items()}
        S._rule_of = lambda cfg: rules[cfg["spec"]]
        S._keyed_run = lambda cfg, cut: runs.append("a run")
        S.book_fills = lambda spec, res: runs.append("a book")
        passed = loop_round(said.append)
    finally:
        paths.STATE, C.Struct, C.world_tree, L.table, L.lines, SS.every, S._rule_of, S._keyed_run, S.book_fills = was
    chk("A ROUND MAKES NO RUN AND NO BOOK: the page open holds a rule on a chart and in the Strategy pane and a strategy is saved over a universe - the loop's round makes the "
        "page's tree and the saved clustering's table and lines, and comes to no door of a run or a book", passed and trees == [("sp500", "6M")] and tables == ["table", "lines"] and runs == [],
        (passed, trees, tables, runs, said))


def _selftest():
    import scratch
    import numpy as np
    import lineage as L
    import paths
    import rounds
    started_on = paths.STATE
    left = rounds.held(started_on)                       # the state this rig was started on: its rounds as they lie, compared at the end
    fails = []

    def chk(name, cond, note=""):
        print(("PASS  " if cond else "FAIL  ") + name + ("" if cond else "  " + str(note)))
        if not cond:
            fails.append(name)
    U = 1_000_000_000 * 86400
    st = np.arange(8, dtype=np.int64) * U
    en = st + U
    mk = lambda key, circles: {"key": key, "inside": [t for m_ in circles for t in m_], "root": {"id": "r", "atoms": [], "children": [{"id": "r.%d" % i, "atoms": list(m_), "children": [], "topdv": m_[0]} for i, m_ in enumerate(circles)]}}
    trees = {int(en[1]): mk("k1", [["A", "B", "C"], ["D", "E"]]), int(en[4]): mk("k2", [["A", "B", "C"], ["D", "E"]]), int(en[6]): mk("k3", [["A", "B"], ["C", "D", "E"]]), int(en[7]): mk("k4", [["A", "B"], ["C", "D", "E"]])}
    names = ["A", "B", "C", "D", "E"]
    Cx = np.array([[10, 11, 12, 13, 14, 15, 16, 17], [20, 20, 22, 22, 24, 24, 26, 26], [30, 33, 30, 33, 30, 33, 30, 33], [5, 6, 5, 6, 5, 6, 5, 6], [8, 8, 9, 9, 8, 8, 9, 9]], dtype=float)
    saved = (L.TREES, L.BIRTHS, L.MATRIX, L.TABLE_DIR, L.VERSION)
    td = Path(scratch.folder(prefix="orchard-maker-"))
    built = [0]
    was_build = L._tree

    def counting(g_, birth_):
        built[0] += 1
        return was_build(g_, birth_)
    try:
        L.TREES = lambda birth: trees.get(int(birth))
        L.MATRIX = lambda ids, size, b, parts: L.rig_matrix(ids, st, en, Cx[[names.index(t) for t in ids]], Cx[[names.index(t) for t in ids]], size, parts, b)
        L.TABLE_DIR = td
        L.BIRTHS = [int(en[1]), int(en[4])]
        L.VERSION = lambda: "two births"
        reads = [({"g": "cluster", "set": "sp500", "window": "all", "res": "1D", "cadence": "1W"}, "rebal")]
        L._TABLES.clear(); L._LINES.clear()
        made = one_round(reads, log=lambda *_: None)
        chk("A ROUND MAKES WHAT THE SAVED WORK READS: the table and the lines of each grouping the saved strategies trade, kept", made and L._path_of(L.check(reads[0][0])).exists(), made)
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
        L.TREES, L.BIRTHS, L.MATRIX, L.TABLE_DIR, L.VERSION = saved
        L._TABLES.clear(); L._LINES.clear()
    _rig_trees(chk)
    _rig_no_run(chk)
    import scratch
    was_state, said_ = paths.STATE, []
    try:
        paths.STATE = Path(scratch.folder(prefix="orchard-maker-rounds-"))
        def deep():                                      # the place a failing round rose in: a frame below the round
            raise ValueError("could not broadcast input array from shape (2226,) into shape (2225,)")
        passed = loop_round(said_.append, round_=lambda: deep())
        failing_ = rounds.failing()
        frame_ = "maker.py:%d in deep" % (deep.__code__.co_firstlineno + 1)
        chk("A ROUND THAT RAISES IS SAID AT ONCE: the loop goes on, its log says it, and the maker's round word is failing, in its words and the innermost frame it rose in (file:line in its function), one line",
            passed is False and any("a round failed" in m and frame_ in m and "\n" not in m for m in said_) and "broadcast" in failing_.get("maker", "") and frame_ in failing_.get("maker", ""), (said_, failing_, frame_))
        loop_round(said_.append, round_=lambda: None)
        chk("...and the next round that passes clears it", "maker" not in rounds.failing(), rounds.failing())
    finally:
        paths.STATE = was_state
    chk("THE RIG LEFT THE STATE IT WAS STARTED ON UNTOUCHED: its rounds folder (each word's bytes, or its absence) is as it was at the rig's first line",
        rounds.held(started_on) == left, (left, rounds.held(started_on)))
    print("RESULT:", "ALL PASS" if not fails else "%d FAIL" % len(fails))
    return not fails


if __name__ == "__main__":
    if "--selftest" in sys.argv:
        sys.exit(0 if _selftest() else 1)
    if "--once" in sys.argv:
        the_round()
        sys.exit(0)
    if "--loop" in sys.argv:
        loop()
