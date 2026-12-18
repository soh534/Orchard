# -*- coding: utf-8 -*-
"""THE RESEARCH RUNS' TOOL. An agent that develops strategies uses the app as a person does, in an instance standing at an earlier moment M
(proving.env(at=M): nothing after M is readable there), and a strategy it made is judged on the candles after M by an instance standing at
the world's end - never by the instance it works in. A result can only come into being that way:

  a research bench   an app instance standing at M, a proving instance whose state is KEPT (proving.bench) - empty when first stood, for
                     everything saved on the machine was made after M knowing what came after: what the agent saves there, as the machine
                     (app/machine_page.py), is its work in progress, in that bench's own files
  a judgment         the Strategy pane's own ask of one saved strategy, unchanged, made of an instance standing at the world's end for the
                     length of the ask, its figures the reply's own for two windows: AFTER (M .. the world's end) and BEFORE (the history's
                     start .. M); the run itself over the whole history, as the pane's
  the ledger         every judgment ever asked, append-only (.local/research/ledger.jsonl): a judgment is written there before anything is
                     printed, so how many distinct recipes were judged against one M is the ledger's count, never the agent's word
  a result           a strategy whose judgment the ledger holds, published into the machine's half of the saved list on live

  python app/research.py stand --at <ms>               the bench at M (epoch ms): found when one stands there, else stood; its address
  python app/research.py judge <name> --at <ms>        the machine's strategy of that name on the bench at M, judged (or its kept judgment)
  python app/research.py ledger [--at <ms>]            the judgments, oldest first
  python app/research.py publish <name> --at <ms> [--to <port>]   saved as the machine on live (8770) - only a recipe the ledger judged as it is now
  python app/research.py stop --at <ms>                the bench at M stopped; what it saved stays
  python app/research.py --selftest                    the rig (pure: stand-ins for the instances, the supervisor and the store)

A bench and the instance a judgment asks YIELD TO THE SUPERVISOR'S RUNS: their state's maker names it (proving.bench), and the server
itself starts no work while a gate, a landing or the nightly runs - its start loads nothing, a read is answered 'waiting: ...' in its words
(serve.py _yielded) - whoever asks: this tool (proving.ask waits on it, saying so in one line), or the agent's page (the pane says it).

WHAT THIS CANNOT PREVENT: an agent with a shell can stand an instance of its own, or ask one at the world's end itself; nothing on the
machine tells that ask from any other. The ledger counts what was judged through this tool, and a result is only what this tool published -
an agent that looked elsewhere first leaves no line here."""
import hashlib
import json
import os
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT / "library"))   # THE one hop: app -> library
import env  # noqa: E402,F401                        # where this process stands: where its starter named it, else a session's own (env.stand_as)
import modes  # noqa: E402
import paths  # noqa: E402

MODES = {"stand": {"--at": int}, "judge": {"<name>": str, "--at": int}, "ledger": {"--at": int}, "publish": {"<name>": str, "--at": int, "--to": int},
         "stop": {"--at": int}, "--selftest": {}}
FIGURES = ("gainYr", "fall", "medianMonth", "worstMonth", "upShare", "trades", "heldMax", "atWork", "years")   # THE REPORT'S FORMAT: the reply's own figures of a window (strategy.year_months, the one arithmetic) - the line above the grid, then the years x months grid itself
GROSS = "gross: before costs and slippage - the judgment pays no cost model yet"
KNOWN = ("KNOWN: prices are in the units known at the bench's moment, but company facts are stamped at the world's build (share count, sector, "
         "trailing earnings) - read them as the world's end knows them")
MARK = {"X-Orchard-Machine": "1"}                     # the machine's mark (serve.py _machine; app/machine_page.py MARK)


class Refused(Exception):
    """A word the tool will not do, in words for the one who asked."""


def asked(port, path, body=None, headers=None, log=print):
    """An ask of an instance (proving.ask: a yielding instance's 'waiting' said and waited on) -> (status, the reply as JSON, or its text)."""
    import proving
    code, got, _secs = proving.ask(port, path, body, headers, log=log)
    try:
        return code, json.loads(got)
    except ValueError:
        return code, {"error": got.decode("utf-8", "replace")[:500]}


# ---- what the tool keeps -----------------------------------------------------------------------------------------------------------
def home(at):
    return paths.RESEARCH / str(int(at))


def bench_store(at):
    """The bench's saved list, the user's file's place in its state (the machine's half beside it: paths.machine_made)."""
    import proving
    return Path(proving.named(home(at) / "state")["ORCHARD_STRATEGIES"])


def digest(recipe):
    """A recipe's identity: its JSON, keys in order, hashed - the same recipe however its keys came."""
    return hashlib.sha256(json.dumps(recipe, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")).hexdigest()


def read_ledger():
    f = paths.RESEARCH / "ledger.jsonl"
    if not f.exists():
        return []
    return [json.loads(x) for x in f.read_text(encoding="utf-8").splitlines() if x.strip()]


def append(line):
    """One line at the ledger's end - never rolled, never rewritten: the count of what was judged is the whole file's."""
    paths.RESEARCH.mkdir(parents=True, exist_ok=True)
    with open(paths.RESEARCH / "ledger.jsonl", "a", encoding="utf-8") as fh:
        fh.write(json.dumps(line, sort_keys=True, ensure_ascii=False) + "\n")
        fh.flush()


def judged(at, dig, end=None, code=None):
    """A JUDGMENT IS KEYED BY WHAT IT READ: the recipe, M, the world's end and the code - the ledger's newest judgment of the recipe `dig`
    against `at` of that end and that code (both None: of any), or None."""
    return next((x for x in reversed(read_ledger()) if x["kind"] == "judged" and x["at"] == int(at) and x["digest"] == dig
                 and (end is None or x["end"] == int(end)) and (code is None or x["code"] == code)), None)


def distinct(at):
    """The recipes judged against `at`, by digest, in the order first judged."""
    out = []
    for x in read_ledger():
        if x["kind"] == "judged" and x["at"] == int(at) and x["digest"] not in out:
            out.append(x["digest"])
    return out


def machine_recipe(at, name):
    """The recipe the machine saved under `name` on the bench at `at`, as its store holds it now (saved_strategies.listing, the one accessor)."""
    import saved_strategies as ss
    if not home(at).exists():
        raise Refused("no research bench was stood at %s: stand one first (research.py stand --at %d)" % (words(at), at))
    got = ss.listing(bench_store(at))
    if name not in got["machine"]:
        raise Refused("the bench at %s holds no strategy the machine saved named %r - it holds %s" % (words(at), name, ", ".join(repr(n) for n in got["machine"]) or "none"))
    return got["strategies"][name]


def words(at):
    import exchange_time as XT
    return "%s New York" % XT.wall(int(at) * 1_000_000)


def ordinal(n):
    return "%d%s" % (n, "th" if 10 <= n % 100 <= 20 else {1: "st", 2: "nd", 3: "rd"}.get(n % 10, "th"))


def code_sha():
    """The code a judgment ran: the checkout's commit, and what its app and library hold beside it - None when nothing, else the digest of
    the change itself (the files changed, their difference and every new file's bytes), so two different changes are two codes."""
    r = subprocess.run(["git", "rev-parse", "HEAD"], cwd=str(ROOT), capture_output=True, text=True)
    st = subprocess.run(["git", "status", "--porcelain", "--untracked-files=all", "--", "app", "library"], cwd=str(ROOT), capture_output=True)
    if not st.stdout.strip():
        return {"sha": r.stdout.strip() or None, "changed": None}
    h = hashlib.sha256(st.stdout)
    h.update(subprocess.run(["git", "diff", "HEAD", "--", "app", "library"], cwd=str(ROOT), capture_output=True).stdout)
    for line in st.stdout.decode("utf-8", "replace").splitlines():
        if line.startswith("??"):
            h.update((ROOT / line[3:].strip().strip('"')).read_bytes())
    return {"sha": r.stdout.strip() or None, "changed": h.hexdigest()[:16]}


# ---- the words ---------------------------------------------------------------------------------------------------------------------
def stand(at, log=print, starter=None):
    """THE BENCH AT M: the one standing there when its record names a process that runs, answers at M and runs the checkout's code as it stands;
    else stood (proving.Instance, its state kept: proving.bench) and recorded. -> its record."""
    import fileio
    import proving
    import procs
    at = proving.stands(int(at))                                  # a moment that does not stand is refused in its words (ValueError)
    rec_f = home(at) / "standing.json"
    if rec_f.exists():
        rec = fileio.read_json(rec_f)
        p_ = procs.heard(rec.get("proc"))
        code, got = (asked(rec["port"], "/proving", log=log) if procs.running(p_) else (0, {}))
        if code == 200 and got.get("now") == at and got.get("code") == proving.code_stamp(ROOT):
            return dict(rec, found=True)
        if procs.running(p_):
            log("the bench at %s runs code other than the checkout's as it stands: stood again (what it saved stays)" % words(at))
            procs.kill_tree(p_)
    inst = (starter or proving.Instance)(at, log=lambda *_: None, state=home(at) / "state", made=proving.bench, detached=True)
    rec = {"at": at, "port": inst.port, "proc": inst.proc, "log": str(inst.log_path)}
    fileio.write_json(rec_f, rec)
    return dict(rec, found=False)


def said_stand(rec):
    p = rec["port"]
    return "\n".join([
        "%s the research bench standing at %s (%d)" % ("found" if rec["found"] else "stood", words(rec["at"]), rec["at"]),
        "  its address    http://127.0.0.1:%d/index.html   - nothing after %s is readable there" % (p, words(rec["at"])),
        "  open it as the machine (a strategy saved there is the machine's, in the bench's own files):",
        "                 import machine_page; with machine_page.opened(%d) as page: ...   (app/machine_page.py)" % p,
        "  judge one      python app/research.py judge <name> --at %d" % rec["at"],
        "  " + KNOWN])


def ask_of(spec, t0=None, t1=None):
    """THE STRATEGY PANE'S OWN ASK of a saved strategy loaded and tested (index.html _btS.key with signalCfg and btArgs for a strategy chip):
    strategy=signal, its spec, its column the spec itself (signalCol of a strategy chip), its fill 'close' (a reader's), the window two moments
    - an end left out is the server's own (the data's first candle, the world's reach); what the pane takes from its page and not from the
    strategy (the lookback W and the benchmark: measured on the real run, neither moves the four figures) is left out, so the server's own
    default answers; the candle size is the strategy's own (rule_strategy.own_res, as the books made with the world read it) -
    refused, in words, where a word of it reads the chart's candles: its figures would be the chart's, and a result is reproducible from
    the saved strategy alone."""
    import urllib.parse
    import rule_strategy as RS
    import rules as RL
    own = RS.own_res(RL.decode(spec))
    if own is None:
        raise Refused("a word of this strategy reads the chart's candles, so its figures are whatever chart it is loaded on: save it with "
                      "the candles each line reads named, and judge it then")
    q = [("strategy", "signal")] + ([("t0", str(t0))] if t0 is not None else []) + ([("t1", str(t1))] if t1 is not None else []) + [("res", str(own)), ("spec", spec), ("col", spec), ("exec", "close")]
    return "/backtest?" + urllib.parse.urlencode(q)


def figures(reply):
    """The figures a strategy is judged by, as the reply names them (bt.months: strategy.year_months) - or the reply's refusal. A figure the
    reply does not hold is refused by name: a judgment never prints a figure it was not given."""
    if not isinstance(reply, dict) or reply.get("error"):
        raise Refused("the server refused it: %s" % ((reply or {}).get("error") if isinstance(reply, dict) else reply))
    m = (reply.get("bt") or {}).get("months")
    if not m:
        raise Refused("the server's reply holds no figures for that window (no value of the book in it)")
    lacks = [k for k in FIGURES if k not in m]
    if lacks:
        raise Refused("the server's reply holds no %s for that window" % ", ".join(lacks))
    return {k: m[k] for k in FIGURES}


def judge(at, name, log=print, end=None, ender=None, code=None):
    """A JUDGMENT: the recipe of `name` on the bench at M as it is now; kept when the ledger holds a judgment of it against M of the world's end
    and the code as they are now (`end`: the world's end, `code`: code_sha's, both read here when not handed in); else the pane's own ask for
    AFTER and BEFORE of an instance standing at the world's end (`ender`: how it is stood), the ledger's line written, then returned. A
    refusal (the strategy's or the server's) writes no line: nothing was judged."""
    import proving
    at = int(at)
    recipe = machine_recipe(at, name)
    dig = digest(recipe)
    end = proving.moment() if end is None else int(end)
    code = code_sha() if code is None else code
    kept = judged(at, dig, end, code)
    if kept is not None:
        return dict(kept, kept=True)
    after_p, before_p = ask_of(recipe["spec"], t0=at), ask_of(recipe["spec"], t1=at)
    inst = (ender or proving.Instance)(end, log=lambda *_: None, made=proving.bench)
    try:
        after = figures(asked(inst.port, after_p, log=log)[1])
        before = figures(asked(inst.port, before_p, log=log)[1])
    finally:
        inst.stop()
    seen = distinct(at)
    line = {"kind": "judged", "when": time.strftime("%Y-%m-%d %H:%M:%S %z"), "at": at, "end": int(end), "name": name, "recipe": recipe, "digest": dig,
            "after": after, "before": before, "asks": {"after": after_p, "before": before_p}, "code": code, "n": len(seen) + (dig not in seen)}
    append(line)                                                  # THE LEDGER BEFORE ANYTHING IS PRINTED
    return dict(line, kept=False)


def pct(v, signed=True):
    if v is None:
        return "none"
    return ("%+.1f %%" if signed else "%.1f %%") % (100.0 * v)


MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")


def said_window(f):
    """ONE WINDOW IN THE REPORT'S FORMAT: the line - gain a year, deepest fall, median month, worst month, months up,
    trades, names held at once, at work, in the Strategy pane's own words - and under it the grid, one row per year, one column per month,
    the year's total at the right; a month with no value is blank."""
    up = "none" if f["upShare"] is None else "%d %%" % round(100 * f["upShare"])
    out = ["  %s a year · deepest fall %s · median month %s · worst month %s · months up %s · %s trades · up to %s names at once · at work %s"
           % (pct(f["gainYr"]), pct(f["fall"]), pct(f["medianMonth"]), pct(f["worstMonth"]), up, f["trades"], f["heldMax"], pct(f["atWork"], signed=False)),
           "  %-6s" % "" + "".join("%8s" % m for m in MONTHS) + "%9s" % "year"]
    for y in f["years"]:
        out.append("  %-6d" % y["year"] + "".join("%8s" % ("" if v is None else "%+.1f" % (100.0 * v)) for v in y["months"]) + "%9s" % ("%+.1f" % (100.0 * y["total"])))
    return out


def said_judgment(j):
    out = ["%s %r (recipe %s) - the %s recipe judged against the candles after %s%s" % ("kept judgment of" if j["kept"] else "judged", j["name"], j["digest"][:12], ordinal(j["n"]), words(j["at"]),
                                                                                   " (asked before: no new line)" if j["kept"] else ""),
           "  " + GROSS, "AFTER (M ..)"] + said_window(j["after"]) + ["BEFORE (.. M)"] + said_window(j["before"])
    out.append("  the two windows meet at M: the close at %s is the last value of BEFORE and the first of AFTER (the pane's own window)" % words(j["at"]))
    out.append("  the code: %s%s; the world's end %s" % ((j["code"]["sha"] or "?")[:12], (" with app or library changed from it (%s)" % j["code"]["changed"]) if j["code"]["changed"] else "", words(j["end"])))
    return "\n".join(out)


def said_ledger(at=None):
    lines = [x for x in read_ledger() if at is None or x["at"] == int(at)]
    if not lines:
        return "the ledger holds no judgment%s" % ("" if at is None else " against %s" % words(at))
    pub = {(x["at"], x["digest"]): x for x in lines if x["kind"] == "published"}
    out = []
    for x in lines:
        if x["kind"] != "judged":
            continue
        p = pub.get((x["at"], x["digest"]))
        out.append("%s  %-40s M %s  end %s  n=%d  after: gain %s, fall %s, in %s, %s trades  before: gain %s, fall %s%s" % (
            x["when"], repr(x["name"])[:40], words(x["at"]), words(x["end"]), x["n"], pct(x["after"]["gainYr"]), pct(x["after"]["fall"]), pct(x["after"]["atWork"], False), x["after"]["trades"],
            pct(x["before"]["gainYr"]), pct(x["before"]["fall"]), ("  published %s on :%s" % (p["when"], p["to"])) if p else ""))
    return "\n".join(out)


def publish(at, name, to=None, log=print, end=None, code=None):
    """A RESULT: the recipe of `name` as it is now, only if the ledger's newest judgment of exactly it against M is of the world's end and the
    code as they are now (`end`, `code`: read here when not handed in); saved into the machine's half of the saved list at `to` (live's port
    when none: supervisor.SERVER_PORT) as the machine. The server's refusal comes back in its words; a save the server took is the ledger's
    published line."""
    import proving
    at = int(at)
    recipe = machine_recipe(at, name)
    dig = digest(recipe)
    j = judged(at, dig)
    if j is None:
        raise Refused("the ledger holds no judgment of %r as it is now (recipe %s) against the candles after %s: judge it first - only a judged recipe is a result" % (name, dig[:12], words(at)))
    end = proving.moment() if end is None else int(end)
    code = code_sha() if code is None else code
    moved = ([("the world's end was %s, it is %s now" % (words(j["end"]), words(end)))] if j["end"] != end else []) + \
            ([("the code was %s, it is %s now" % (said_code(j["code"]), said_code(code)))] if j["code"] != code else [])
    if moved:
        raise Refused("judge it again: the world has moved since %r was judged (%s)" % (name, "; ".join(moved)))
    if to is None:
        import supervisor
        to = supervisor.SERVER_PORT
    import urllib.parse
    code, got = asked(int(to), "/saved?do=save&name=" + urllib.parse.quote(name, safe=""), body=json.dumps(recipe).encode("utf-8"), headers=dict(MARK, **{"Content-Type": "application/json"}), log=log)
    if code != 200 or not isinstance(got, dict) or got.get("error") or name not in (got.get("machine") or []):
        raise Refused("the server at :%s refused it: %s" % (to, got.get("error") if isinstance(got, dict) else got))
    line = {"kind": "published", "when": time.strftime("%Y-%m-%d %H:%M:%S %z"), "at": at, "name": name, "digest": dig, "to": int(to)}
    append(line)
    return j, line


def said_code(c):
    return "%s%s" % ((c.get("sha") or "?")[:12], (" changed (%s)" % c["changed"]) if c.get("changed") else "")


def said_published(j, line):
    a, b = j["after"], j["before"]
    return ("published %r into the machine's saved strategies on :%d - after %s: gain per year %s, worst drawdown %s, worst month %s, in the market %s, %s trades; "
            "before: gain per year %s, worst drawdown %s, worst month %s, in the market %s, %s trades; %s; the %s recipe judged against the candles after %s"
            % (line["name"], line["to"], words(j["at"]), pct(a["gainYr"]), pct(a["fall"]), pct(a["worstMonth"]), pct(a["atWork"], False), a["trades"],
               pct(b["gainYr"]), pct(b["fall"]), pct(b["worstMonth"]), pct(b["atWork"], False), b["trades"], GROSS, ordinal(j["n"]), words(j["at"])))


def stop(at, log=print):
    import fileio
    import procs
    rec_f = home(at) / "standing.json"
    if not rec_f.exists():
        raise Refused("no research bench stands at %s" % words(at))
    p_ = procs.heard(fileio.read_json(rec_f).get("proc"))
    if procs.running(p_):
        procs.kill_tree(p_)
    rec_f.unlink()
    return "the bench at %s stopped; what it saved stays in %s" % (words(at), home(at) / "state")

def main(argv):
    try:
        mode, opt = modes.read(argv, MODES)
    except modes.Refused as r:
        extra = (" - a strategy named like one of the tool's words (%s) is read as that word: save it under another name" % ", ".join(m for m in MODES if not m.startswith("-"))) if "two modes" in str(r) else ""
        print("app/research.py: refused, nothing started: %s%s. The words it knows: %s" % (r, extra, modes.usage(MODES)), file=sys.stderr, flush=True)
        return 2
    if mode == "--selftest":
        return 0 if _selftest() else 1
    if mode != "ledger" and "--at" not in opt:
        print("app/research.py: refused, nothing started: %s names its moment, --at <epoch ms> - no moment is a default" % mode, file=sys.stderr, flush=True)
        return 2
    try:
        if mode == "stand":
            print(said_stand(stand(opt["--at"])), flush=True)
        elif mode == "judge":
            print(said_judgment(judge(opt["--at"], opt["name"])), flush=True)
        elif mode == "ledger":
            print(said_ledger(opt.get("--at")), flush=True)
        elif mode == "publish":
            print(said_published(*publish(opt["--at"], opt["name"], opt.get("--to"))), flush=True)
        elif mode == "stop":
            print(stop(opt["--at"]), flush=True)
    except (Refused, ValueError) as ex:
        print("app/research.py %s: refused: %s" % (mode, ex), file=sys.stderr, flush=True)
        return 1
    return 0


def _selftest():
    """The words on stand-ins (pure): a bench of the rig's own, an instance at the world's end that answers by hand, the code and the world's end named."""
    import shutil
    import scratch
    import base64
    import proving
    import saved_strategies as ss
    import supervisor_doing as SD
    import exchange_time as XT
    SIZE = str(XT.size_named(1, "day"))              # the candles the rig's strategy names
    fails = []

    def chk(name, cond, note=""):
        print(("PASS " if cond else "FAIL ") + name + ("" if cond else " - %r" % (note,)), flush=True)
        if not cond:
            fails.append(name)
    said = []
    CODE, CODE2 = {"sha": "c" * 40, "changed": None}, {"sha": "c" * 40, "changed": "0123456789abcdef"}
    td = Path(scratch.folder(prefix="orchard-research-"))
    was = (paths.RESEARCH, proving.ask, paths.MIXES, paths.BOOKS, os.environ.get(SD.YIELDS))
    asks = []
    replies = {}

    def hand_ask(port, path, body=None, headers=None, timeout=1200, log=None):
        asks.append((port, path, body, dict(headers or {})))
        code, obj = replies.get(path.split("?")[0], (200, {}))
        if callable(obj):
            obj = obj(path)
        return code, json.dumps(obj).encode("utf-8"), 0.0

    class Ender:
        stopped = []

        def __init__(self, at, log=None, made=None, state=None, detached=False):
            self.port, self.made = 7001, made

        def stop(self):
            Ender.stopped.append(self.made)
    try:
        paths.RESEARCH, proving.ask = td / "research", hand_ask
        os.environ[SD.YIELDS] = "1"                                          # a starter's environment that names it: an instance it stands yields only by its state's maker
        paths.MIXES, paths.BOOKS = td / "mixes.json", td / "books"           # who names a saved strategy (lines.kept_names) reads the rig's own, never the user's
        at = 1_790_000_000_000
        e = proving.bench(home(at) / "state")
        empty = (ss.listing(bench_store(at)) == {"strategies": {}, "machine": []} and not list(Path(e["ORCHARD_BOOKS"]).iterdir()) and not Path(e["ORCHARD_LINES"]).exists())
        stands_was, proving.stands = proving.stands, int                     # the rig has no world: its moment stands by its word here
        try:
            yields_ = (e.get(SD.YIELDS) == "1", SD.YIELDS in proving.env(base=dict(os.environ), at=at), SD.YIELDS in proving.prepare(td / "prep", at))
        finally:
            proving.stands = stands_was
        rule = lambda n: {"buy": [{"while": [{"src": "rsi:2~s/%s" % SIZE, "what": "below", "obj": {"num": n}}], "exec": "next_open"}], "sell": [{"while": [{"src": "rsi:2~s/%s" % SIZE, "what": "above", "obj": {"num": 70}}], "exec": "next_open"}], "universe": {"kind": "sp500"}, "slots": 5}
        spec = lambda r: "rule:" + base64.urlsafe_b64encode(json.dumps(r).encode("utf-8")).decode("ascii").rstrip("=")
        recipe = lambda n: {"rule": {"buy": [], "sell": []}, "spec": spec(rule(n)), "universe": {"kind": "sp500"}}
        ss.save("mine", recipe(5), bench_store(at), machine=True)
        ss.save("by hand", recipe(6), bench_store(at), machine=False)
        proving.bench(home(at) / "state")
        chk("A BENCH STARTS EMPTY AND IS KEPT: nothing saved on the machine copied in - no saved strategy, no book, no saved line; made again, what the machine saved there stays",
            empty and set(ss.listing(bench_store(at))["machine"]) == {"mine"}, ss.listing(bench_store(at)))
        chk("AN INSTANCE ON A BENCH YIELDS TO THE SUPERVISOR'S RUNS - its state's maker names it; a proving instance's environment never carries it from its starter's, "
            "and a copied state (prepare: the moment rig's, the suite's) does not name it", yields_ == (True, False, False), yields_)
        grid = [{"year": 2025, "months": [None] * 10 + [0.031, -0.0425], "total": 1.031 * 0.9575 - 1}, {"year": 2026, "months": [0.012] + [None] * 11, "total": 0.012}]
        months = lambda g: {"bt": {"months": {"gainYr": g, "fall": -0.2, "medianMonth": 0.012, "worstMonth": -0.0425, "upShare": 2 / 3, "trades": 7, "heldMax": 3, "atWork": 0.5, "years": grid}}}
        replies["/backtest"] = (200, lambda p: months(0.1 if "t0=" in p else 0.3))
        held = ss.every(bench_store(at))["mine"]                             # the recipe as the bench's store holds it (its writer's texts)
        j1 = judge(at, "mine", log=said.append, end=at + 10 ** 10, ender=Ender, code=CODE)
        n_lines = len(read_ledger())
        bt = [a for a in asks if a[1].startswith("/backtest")]
        import urllib.parse as up
        q = up.parse_qs(bt[0][1].split("?", 1)[1])
        chk("A JUDGMENT IS THE PANE'S OWN ASK on an instance at the world's end: strategy=signal, the recipe's spec as its spec and its column, its fill close, the strategy's own candles, AFTER from M and BEFORE to M, nothing else; the instance stopped",
            len(bt) == 2 and q == {"strategy": ["signal"], "t0": [str(at)], "res": [SIZE], "spec": [held["spec"]], "col": [held["spec"]], "exec": ["close"]} and "t1=%d" % at in bt[1][1] and "t0=" not in bt[1][1]
            and Ender.stopped == [proving.bench], (bt, Ender.stopped))
        chk("...ITS LEDGER LINE IS WRITTEN BEFORE ANYTHING IS PRINTED: M, the name, the whole recipe and its digest, AFTER and BEFORE as the reply names them, the code, n = 1",
            n_lines == 1 and read_ledger()[0]["digest"] == digest(held) and read_ledger()[0]["recipe"] == held and j1["after"] == months(0.1)["bt"]["months"]
            and j1["before"]["gainYr"] == 0.3 and j1["n"] == 1 and "sha" in j1["code"] and not j1["kept"], read_ledger())
        txt = said_judgment(j1)
        head = "+10.0 % a year · deepest fall -20.0 % · median month +1.2 % · worst month -4.2 % · months up 67 % · 7 trades · up to 3 names at once · at work 50.0 %"
        rows_ = [ln.split() for ln in txt.splitlines() if ln.strip()[:4] in ("2025", "2026")]
        chk("...PRINTED IN THE REPORT'S FORMAT, AFTER THEN BEFORE: each window's line - gain a year, deepest fall, median month, worst month, months up, trades, names at once, at work - "
            "and its grid, a row per year, a column per month (a month with no value blank), the year's total at the right; said gross",
            txt.count(head) == 1 and txt.count("+30.0 % a year") == 1 and txt.index("AFTER (M ..)") < txt.index(head) < txt.index("BEFORE (.. M)") < txt.index("+30.0 % a year")
            and rows_ == [["2025", "+3.1", "-4.2", "-1.3"], ["2026", "+1.2", "+1.2"]] * 2 and txt.count("Jan     Feb") == 2 and GROSS in txt, txt)
        dropped = {}
        for k_ in FIGURES:
            m_ = dict(months(0.1)["bt"]["months"])
            del m_[k_]
            try:
                figures({"bt": {"months": m_}})
                dropped[k_] = None
            except Refused as ex:
                dropped[k_] = str(ex)
        chk("...A FIGURE THE REPLY DOES NOT HOLD IS REFUSED BY NAME - never printed as none: each of the nine dropped in turn",
            all(dropped[k_] and k_ in dropped[k_] for k_ in FIGURES) and len(dropped) == 9, dropped)
        asks.clear()
        j2 = judge(at, "mine", log=said.append, end=at + 10 ** 10, ender=Ender, code=CODE)
        chk("...the same recipe judged again prints the kept judgment: no instance stood, no ask, no line", j2["kept"] and not asks and len(read_ledger()) == 1 and "kept judgment" in said_judgment(j2), asks)
        ss.save("mine", recipe(4), bench_store(at), machine=True)
        j3 = judge(at, "mine", log=said.append, end=at + 10 ** 10, ender=Ender, code=CODE)
        ss.save("mine", recipe(5), bench_store(at), machine=True)
        j4 = judge(at, "mine", log=said.append, end=at + 10 ** 10, ender=Ender, code=CODE)
        chk("...changed, it is another recipe: judged, n rises to 2; changed back, its kept judgment (n 1) and no line",
            j3["n"] == 2 and not j3["kept"] and j4["kept"] and j4["n"] == 1 and len(read_ledger()) == 2 and "the 2nd recipe judged against the candles after" in said_judgment(j3), [x["n"] for x in read_ledger()])
        asks.clear()
        j5 = judge(at, "mine", log=said.append, end=at + 2 * 10 ** 10, ender=Ender, code=CODE)
        j6 = judge(at, "mine", log=said.append, end=at + 2 * 10 ** 10, ender=Ender, code=CODE2)
        j7 = judge(at, "mine", log=said.append, end=at + 2 * 10 ** 10, ender=Ender, code=CODE2)
        try:
            publish(at, "mine", to=7002, log=said.append, end=at + 3 * 10 ** 10, code=CODE2)
            moved_ = None
        except Refused as ex:
            moved_ = str(ex)
        chk("A JUDGMENT IS KEYED BY WHAT IT READ - the recipe, M, the world's end and the code: the same recipe at a later world's end is judged anew, and again under other "
            "code, each a new line; n does not move (it counts recipes: still 2); the same four again is kept; a publish whose newest judgment is of another world's end is refused "
            "(judge it again: the world has moved); the ledger shows each line's end",
            not j5["kept"] and not j6["kept"] and j7["kept"] and len(read_ledger()) == 4 and [x["n"] for x in read_ledger()] == [1, 2, 2, 2] and j6["code"] == CODE2
            and len([a for a in asks if a[1].startswith("/backtest")]) == 4 and moved_ is not None and "judge it again: the world has moved" in moved_
            and said_ledger(at).count(" end %s " % words(at + 2 * 10 ** 10)) == 2, ([x["n"] for x in read_ledger()], moved_))
        replies["/backtest"] = (500, {"error": "the Signal test of an indicator trades one stock: pin one"})
        ss.save("one stock", dict(recipe(3), universe=None), bench_store(at), machine=True)
        refused_ = []
        for nm in ("one stock", "by hand", "nobody"):
            try:
                judge(at, nm, log=said.append, end=at + 10 ** 10, ender=Ender, code=CODE)
            except Refused as ex:
                refused_.append(str(ex))
        chart = dict(recipe(2), spec=spec(dict(rule(2), buy=[{"while": [{"src": "rsi:2", "what": "below", "obj": {"num": 2}}], "exec": "next_open"}])))
        ss.save("reads the chart", chart, bench_store(at), machine=True)
        try:
            judge(at, "reads the chart", log=said.append, end=at + 10 ** 10, ender=Ender, code=CODE)
        except Refused as ex:
            refused_.append(str(ex))
        chk("A REFUSAL IS NO JUDGMENT: the server's refusal in its words, a name of the user's (not the machine's), a name the bench lacks, a strategy whose word reads the chart's candles - each refused in words, no line",
            len(refused_) == 4 and "pin one" in refused_[0] and "holds no strategy the machine saved named 'by hand'" in refused_[1] and "'nobody'" in refused_[2] and "reads the chart's candles" in refused_[3] and len(read_ledger()) == 4, refused_)
        ss.save("mine", recipe(9), bench_store(at), machine=True)
        try:
            publish(at, "mine", to=7002, log=said.append, end=at + 2 * 10 ** 10, code=CODE2)
            unjudged = None
        except Refused as ex:
            unjudged = str(ex)
        ss.save("mine", recipe(5), bench_store(at), machine=True)
        asks.clear()
        replies["/saved"] = (200, {"strategies": {"mine": recipe(5)}, "machine": ["mine"]})
        j_, pub = publish(at, "mine", to=7002, log=said.append, end=at + 2 * 10 ** 10, code=CODE2)
        sv = [a for a in asks if a[1].startswith("/saved")]
        chk("A RESULT IS PUBLISHED ONLY BY ITS DIGEST: a recipe changed since its judgment is refused in words; as judged, it is saved as the machine (the mark, the recipe as the body) and the ledger says it published",
            unjudged is not None and "judge it first" in unjudged and len(sv) == 1 and sv[0][0] == 7002 and sv[0][3].get("X-Orchard-Machine") == "1" and json.loads(sv[0][2]) == held
            and read_ledger()[-1]["kind"] == "published" and read_ledger()[-1]["digest"] == digest(held) and "published 'mine'" in said_published(j_, pub) and "published" in said_ledger(at), (unjudged, sv))
        replies["/saved"] = (400, {"error": "'mine' is the user's saved strategy: the machine saves under a name of its own"})
        try:
            publish(at, "mine", to=7002, log=said.append, end=at + 2 * 10 ** 10, code=CODE2)
            theirs = None
        except Refused as ex:
            theirs = str(ex)
        chk("...the server's own refusal comes back untouched, and no published line", theirs is not None and "'mine' is the user's saved strategy: the machine saves under a name of its own" in theirs and sum(1 for x in read_ledger() if x["kind"] == "published") == 1, theirs)
        import io
        import contextlib
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            c1 = main(["judge", "judge", "--at", "1"])
            c2 = main(["judge", "mine"])
            c3 = main(["bogus"])
        chk("A WORD IT DOES NOT KNOW IS REFUSED, NAMED: a strategy named like a word of the tool says so; a moment not named is refused (no moment is a default); an unknown word",
            (c1, c2, c3) == (2, 2, 2) and "named like one of the tool's words" in err.getvalue() and "no moment is a default" in err.getvalue() and "'bogus'" in err.getvalue(), err.getvalue())
    finally:
        paths.RESEARCH, proving.ask, paths.MIXES, paths.BOOKS = was[:4]
        if was[4] is None:
            os.environ.pop(SD.YIELDS, None)
        else:
            os.environ[SD.YIELDS] = was[4]
        shutil.rmtree(td, ignore_errors=True)
    print("RESULT:", "ALL PASS" if not fails else "%d FAIL" % len(fails), flush=True)
    return not fails


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
