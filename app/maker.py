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

THE USER'S RUNS ARE MADE BEFORE THEY ARE ASKED (2026-12-16: a rule over a long history costs one decision per candle, and a landing that moves
the engine drops every kept run, so the first ask after it waited for each whole): a run is a derivation of the world, the rule and the code, like
a tree, and becomes new when one of them moves. Each round, after the tables and the trees, the user's runs are made: every /backtest ask of each
browser's newest page open (a rule on a chart, the Strategy pane) - at each choice of the chart's candle-size menu (index.html's, read where it is defined), the one the ask stands on first, then by the count of
candles, fewest first - each through the very door the ask reads it by (strategy.runs_asked of strategy.asked: the runs strategy.served reads), so the kept files are the ones the
ask reads. The saved strategies' books are not among them: the refresh makes each with the world (refresh._books), one maker of one
fact. THE MACHINE'S WORK GIVES WAY: the maker stands below the servers that answer the user (env), and a making of a key that a process above it asks lets go
at its next step, what it crossed kept, the ask going on from there (kept.outranked). A GATE, A LANDING AND THE NIGHTLY ARE NEVER DISTURBED:
while the supervisor's status on disk says one runs (supervisor_doing.written), no run starts, and the one in hand is let go - the status
read once as the round's runs begin and by one watch each COUNT_EVERY while they go, so a round of looks reads it once.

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


CHART_SIZES = "stockInterval"                           # the chart's candle-size menu: its id in the page (index.html), where its choices are defined


def menu_of(select_id, page=None):
    """[value]: the choices of a menu of the page as the page offers them - the options of its <select id=...> in app/index.html, read at
    their one definition."""
    from html.parser import HTMLParser
    page = HERE / "index.html" if page is None else page
    got, inside = [], [False]

    class _P(HTMLParser):
        def handle_starttag(self, tag, attrs):
            a = dict(attrs)
            if tag == "select":
                inside[0] = a.get("id") == select_id
            elif tag == "option" and inside[0]:
                got.append(a.get("value"))

        def handle_endtag(self, tag):
            if tag == "select":
                inside[0] = False
    _P().feed(fileio.read_text(page))
    if not got:
        raise ValueError("the page offers no menu %r" % select_id)
    return got


def by_candles(sizes, first, end):
    """`sizes` by the count of their candles from `first` to `end` (the calendar's own count), fewest first."""
    import candles as C
    import exchange_time as XT
    cal = XT.Calendar.xnys()
    return sorted(sizes, key=lambda z: XT.count(cal, int(first), int(end), z, C.SESSION))


def what_the_user_runs(menu=None, first=None, end=None):
    """[query ({name: [value]})]: the user's runs, each once - every /backtest ask of each browser's newest page open (opens.json), each at every
    choice of the chart's size menu: first every one at the size the ask stands on, then the others, by the count of candles, fewest first.
    Nothing the user has not opened; the saved strategies' books are the refresh's (refresh._books)."""
    import paths
    from urllib.parse import urlsplit, parse_qs
    if first is None:
        import dataset_query as dq
        import exchange_time as XT
        first, end = int(dq._load()["matrix"]["starts"][0]), XT.now_ns()
    menu = menu_of(CHART_SIZES) if menu is None else menu
    try:
        opens = fileio.read_json(paths.STATE / "opens.json")      # ABSENT AND UNREADABLE ARE TWO FACTS: no open kept yet is none; unreadable fails the round, said
    except FileNotFoundError:
        opens = {}
    asks, seen = [], set()
    for o in opens.values():
        for p in o.get("asks", []):
            u = urlsplit(p)
            if u.path != "/backtest":
                continue
            q = {k: v for k, v in parse_qs(u.query).items() if k not in ("job", "t0", "t1")}   # the run is the data's through now: the window and the job are the reply's
            if q.get("res"):
                asks.append(q)
    order = by_candles(menu, first, end)
    out = list(asks)                                     # the size each stands on, first
    for z in order:                                      # then every other choice, fewest candles first
        for q in asks:
            out.append(dict(q, res=[z]))
    uniq = []
    for q in out:
        k = json.dumps(q, sort_keys=True)
        if k not in seen:
            seen.add(k)
            uniq.append(q)
    return uniq


def _runs_door():
    """THE DOOR A ROUND MAKES THE USER'S RUNS THROUGH: an ask read as the server reads it (strategy.asked) and the runs its reply is made from
    made (strategy.runs_asked), each once a round however many asks name it - a book over a universe is one run on a chart of any candles.
    The reply is the page's to ask for: nothing of it is worked out here."""
    import strategy as S
    looked = set()

    def door(q):
        for name, make in S.runs_asked(S.asked(q)).items():
            if name not in looked:
                make()
                looked.add(name)
    return door


_REFUSED = set()                                         # the runs whose ask is refused (a size past what the machine runs, a strategy no ask can make): said once by this process


def make_runs(asks, log=print, door=None, doing=None):
    """Each of the user's runs made where the world moved it, a look where it did not - none started while the supervisor's status says a gate, a
    landing or the nightly runs, and the one in hand let go when one begins (its job cancelled: what it crossed is kept). The status is read
    as the runs begin, then by one watch for the round each COUNT_EVERY: a round of looks reads it once. -> what was made, said."""
    import threading
    import derivations as D
    import supervisor_doing as SD
    door = _runs_door() if door is None else door
    doing = SD.written if doing is None else doing
    made = []
    d = doing()
    held, job, over = [d if d.word in SD.HOLDS else None], [None], threading.Event()

    def watch():
        while not over.wait(fileio.COUNT_EVERY):
            d_ = doing()
            if d_.word in SD.HOLDS:
                held[0] = d_                             # said before the cancel: the next run's start reads it
                D.cancel_job(job[0])                     # the run in hand lets go at its next step
                return
    th = threading.Thread(target=watch, name="the maker's watch", daemon=True)
    th.start()
    try:
        for i, q in enumerate(asks):
            job[0] = "maker-%d-%d" % (os.getpid(), i)    # named before the hold is read: a hold said after this read cancels this job
            if held[0] is not None:
                made.append("held, %d of %d runs left: %s" % (len(asks) - i, len(asks), held[0].said))
                break
            D.bind(job[0])
            t0 = time.time()
            what = "a run at %s" % q["res"][0]
            try:
                door(q)
            except D.JobCancelled:
                made.append("%s let go after %.1f s: %s" % (what, time.time() - t0, held[0].said if held[0] is not None else doing().said))
                break
            except ValueError as ex:
                k = json.dumps(q, sort_keys=True)
                if k not in _REFUSED:
                    _REFUSED.add(k)
                    made.append("%s refused: %s" % (what, " ".join(str(ex)[:160].split())))
                continue
            finally:
                D.bind(None)
            if time.time() - t0 >= 1.0:
                made.append("%s made in %.1f s" % (what, time.time() - t0))
    finally:
        over.set()
        th.join()
    for line in made:
        log(line)
    return made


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
            one_round(what_saved_work_reads(), log=say)
            make_trees(what_the_page_opens_on(), log=say)
            make_runs(what_the_user_runs(), log=say)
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


def _rig_runs(chk):
    """THE USER'S RUNS ARE MADE BEFORE THEY ARE ASKED, on a hand page: which runs, in what order; a round makes every one and
    the same asks after it step no decision (an unmoved world, a look); nothing started while the supervisor's work is under way, and the
    run in hand let go when it begins."""
    import scratch
    import paths
    import supervisor_doing as SD
    import derivations as D
    was = paths.STATE
    home = Path(scratch.folder(prefix="orchard-maker-runs-"))
    D1 = 86_400 * 10 ** 9
    first, end = 1_700_000_000 * 10 ** 9, 1_700_000_000 * 10 ** 9 + 400 * D1
    menu = ["1h", "1D", "1W"]                             # a hand menu: its order is the page's, never the round's
    try:
        paths.STATE = home
        (home / "opens.json").write_text(json.dumps({"laptop": {"life": "a", "at": 1, "asks": [
            "/candles?ticker=X&res=1D&t0=1&eth=off", "/backtest?strategy=signal&t0=1&t1=2&res=1D&ticker=X&spec=R&view=chart&job=j-1",
            "/backtest?strategy=signal&t0=5&t1=9&res=1D&ticker=X&spec=R&view=chart&job=j-2"]}}), encoding="utf-8")
        asks = what_the_user_runs(menu=menu, first=first, end=end)
        said = [(q.get("spec", [""])[0], q["res"][0]) for q in asks]
        chk("THE USER'S RUNS, IN ORDER: every /backtest ask of the page open (the window and the job are the reply's: one run), each at every choice of the chart's "
            "menu - the size the ask stands on first, then the others by their count of candles, fewest first; nothing else, no saved strategy's book (%s)" % said,
            said == [("R", "1D"), ("R", "1W"), ("R", "1h")], said)
        stepped, runs_ = [0], {}

        def door(q):                                       # a hand door: a run made once, kept; asked again, a look
            k = json.dumps(q, sort_keys=True)
            if k not in runs_:
                runs_[k] = 1
                stepped[0] += 10
        looked = [0]

        def free():
            looked[0] += 1
            return SD.Doing("nothing under way", None, None, None, "none runs")
        make_runs(asks, log=lambda *_: None, door=door, doing=free)
        first_round = stepped[0]
        looked[0] = 0
        make_runs(asks, log=lambda *_: None, door=door, doing=free)
        chk("A ROUND MAKES EVERY ONE OF THE USER'S RUNS, and the same asks after it step no decision (an unmoved world: a look) - the supervisor's status read once by "
            "that round of %d looks (%d reads)" % (len(asks), looked[0]),
            len(runs_) == len(asks) and first_round == 10 * len(asks) and stepped[0] == first_round and looked[0] == 1, (len(runs_), first_round, stepped[0], looked[0]))
        called = []
        busy = lambda: SD.Doing("under way", "gate", "abc", "now", "the supervisor's gate for abc runs")
        held = make_runs(asks, log=lambda *_: None, door=lambda q: called.append(q), doing=busy)
        chk("NOTHING STARTED WHILE THE SUPERVISOR'S WORK IS UNDER WAY: no run asked, the round said held", not called and held and held[0].startswith("held"), (called, held))
        reads, began = [0], []

        def turning():                                     # the supervisor's gate begins once the first run is in hand
            reads[0] += 1
            return busy() if began else free()

        def long_door(q):
            began.append(q)
            t0 = time.time()
            while time.time() - t0 < 30:
                D.check()                                  # the run's next step
                time.sleep(0.01)
        t0 = time.time()
        let = make_runs(asks, log=lambda *_: None, door=long_door, doing=turning)
        chk("...AND THE RUN IN HAND LETS GO WHEN A GATE BEGINS: at its next step after the status says so, no other run started",
            len(began) == 1 and let and "let go" in let[0] and time.time() - t0 < 5, (len(began), let, time.time() - t0))
    finally:
        paths.STATE = was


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
    _rig_runs(chk)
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
        one_round(what_saved_work_reads())
        make_runs(what_the_user_runs())
        sys.exit(0)
    if "--loop" in sys.argv:
        loop()
