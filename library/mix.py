"""THE MIX: several saved strategies run together - each a
SLEEVE given an ALLOCATION of the mix's equity; RESET to the allocations at the first candle of each month, or never; BORROWING charged on
the net debit - the money in positions beyond the equity - by the time elapsed, when the allocations sum past one; idle cash earning
nothing; an allocation applies to the sleeve's own path, so a sleeve not fully invested never moves another's. Seen inside-out through
the Strategy pane: the same record as one strategy's (what is held at each candle, the equity, the drawdowns, every trade with its
sleeve, the ledger reconciled to the curve less the interest) and each sleeve's own path beside the mix's.

  A SAVED MIX (saved_mixes.json beside the saved strategies - paths.MIXES; one reader, one writer, written whole):
  {name: {"sleeves": [{"name": a saved strategy's name, "allocation": 1.0}, ...], "reset": a candle size (1M: each month) | "never", "borrowing": 0.06}}
  EVERY PAIR OF A SET: {"pairs": {"universe": a set ({"kind": a universe} or {"list": [ids]}), "n": 50, "size": "1D", "form": "log"}, "reset": ..., "borrowing": ...} in place of
  "sleeves": each pair of the set is a sleeve, allocation 1 / the pairs, one account always in one of its two names by the pair's rule: the first name while the line is above its SMA n, the other while below, at the next open (pair_rules: two plain rules
  in the language, built from the recipe and never stored; strategy.account's one book: a rotation among names, so the money moves inside the pair). Before the line can be read the account stands in cash. The line ("form"): the log of the ratio, so a pair
  has no top ('A/B above its average' and 'B/A below its average' are one condition), or the ratio itself, the earlier name of the set on top.
  (borrowing: a rate a year). A sleeve is a saved strategy that trades a universe, run as the chart would run it from the spec the page
  built when it was saved (recipe["spec"] - the page is the one builder of a rule's spec); its book is the slot book (strategy.account),
  every sleeve on ONE grid of candles of the pane's size over the window.
  THE ARITHMETIC (the research's own portfolio rule, 2026-10-20): at the window's first candle the mix is worth 1 and each sleeve is
  handed allocation x 1; between resets a sleeve's money follows its own book - money = allocation x base x V(k) / V(k at the last
  reset); the money in positions = the sum of each sleeve's money x its invested share; a candle's interest = borrowing x the years
  elapsed since the candle before x max(0, positions - the equity at the candle before), taken from the base; the equity = the base +
  the sum over sleeves of (money - allocation x base); at a reset (the first candle of each candle of the reset's size - a month's, read
  with the calendar's size API, the same rule at every size) the base becomes the equity at the candle before and every sleeve is
  handed allocation x base again.
  THE LEDGER is exact: each sleeve's trades are read per reset segment (trades.in_window from the segment's base to its end, results in
  units of the sleeve's value at the base, times the sleeve's allocation of that segment), a part's result carrying its share of the
  earlier segments' open results; realized + open - interest = the curve, residual 0.

  every(path), save(name, mix, path), delete(name, path), check(mix)      run(cfg) -> the pane's reply, the shape strategy.run gives
  combine(G, sleeves, a, b, reset, borrowing) -> (bt, ledger, extras)      the arithmetic on books already run (the rigs call it)

Run: python mix.py (rigs on constructed books and a hand grid)."""
import json
import sys

import env                                               # before any native library: OpenBLAS reads its thread count as it loads (env.py)
import numpy as np

import candles as _c
import dataset_query as dq
import exchange_time as XT
import fileio
import lines
import paths
import rules as RL
import trades as T

NEVER = "never"                                    # the reset's other choice: a candle size (1M: the first candle of each month - the research's), or never


# ---------------------------------------------------------------- the store
PAIR_FORMS = {"log": "the log of the ratio against its own SMA: a pair has no top", "ratio": "the ratio against its own SMA, the earlier name of the set on top"}


def _path(path):
    return paths.MIXES if path is None else path


def named(name):
    n = (name or "").strip()
    if not n or len(n) > 80:
        raise ValueError("a saved mix is named: 1 to 80 characters (got %r)" % name)
    return n


def _check_pairs(p):
    """Every pair of a set: its set, the SMA's count of candles, their size, and the line it reads."""
    if not isinstance(p, dict) or set(p) != {"universe", "n", "size", "form"}:
        raise ValueError("every pair of a set is its universe, its n, its size and its form: %r" % (p,))
    u = p["universe"]
    if not isinstance(u, dict) or not ((set(u) == {"kind"} and u["kind"] in dq.UNIVERSES) or (set(u) == {"list"} and isinstance(u["list"], list) and len(set(u["list"])) >= 2)):
        raise ValueError("every pair of a set reads a universe, or a list of at least two names: %r" % (u,))
    if not isinstance(p["n"], int) or isinstance(p["n"], bool) or p["n"] < 2:
        raise ValueError("a pair's SMA counts at least 2 candles: %r" % (p["n"],))
    XT.size_of(p["size"])
    if p["form"] not in PAIR_FORMS:
        raise ValueError("a pair reads the log of its ratio or the ratio: %r" % (p["form"],))


def check(m):
    if not isinstance(m, dict) or set(m) - {"sleeves", "pairs", "reset", "borrowing"} or ("sleeves" in m) == ("pairs" in m):
        raise ValueError("a mix is its sleeves or every pair of a set, its reset and its borrowing: %r" % (sorted(m) if isinstance(m, dict) else m))
    if "pairs" in m:
        _check_pairs(m["pairs"])
    sl = m.get("sleeves", [{"name": "every pair", "allocation": 1}])
    if not isinstance(sl, list) or not sl:
        raise ValueError("a mix holds at least one sleeve")
    for s in sl:
        if not isinstance(s, dict) or set(s) != {"name", "allocation"} or not isinstance(s["name"], str) or not s["name"].strip():
            raise ValueError("a sleeve is a saved strategy's name and its allocation: %r" % (s,))
        if not isinstance(s["allocation"], (int, float)) or isinstance(s["allocation"], bool) or not (s["allocation"] > 0):
            raise ValueError("a sleeve's allocation is a number above 0 (1 = the whole equity): %r" % (s["allocation"],))
    if m.get("reset") != NEVER:
        try:
            XT.size_of(m.get("reset"))                                            # a candle size (the first candle of each one), or never
        except ValueError:
            raise ValueError("a mix resets to its allocations at the first candle of each candle of a size (1M: each month), or never: %r" % (m.get("reset"),))
    if not isinstance(m.get("borrowing"), (int, float)) or isinstance(m["borrowing"], bool) or m["borrowing"] < 0:
        raise ValueError("a mix's borrowing is a rate a year, 0 or more: %r" % (m.get("borrowing"),))
    return m


def every(path=None):
    p = _path(path)
    got = fileio.read_json(p) if p.exists() else {}
    if not isinstance(got, dict):
        raise ValueError("%s is not a list of named mixes" % p)
    return {k: got[k] for k in sorted(got, key=str.casefold)}


def _sleeves_saved(m):
    """A mix names saved strategies: the construction holds no name that resolves to nothing."""
    import saved_strategies
    saved = saved_strategies.every()
    gone = [sl["name"] for sl in m.get("sleeves", ()) if sl["name"] not in saved]
    if gone:
        raise ValueError("the mix's sleeve %s is not among the saved strategies" % ", ".join(repr(x) for x in gone))


def save(name, m, path=None):
    n = named(name)
    check(m)
    with fileio.folder_lock(_path(path)):                     # ONE WRITER AT A TIME (2026-11-10): every server on the machine's data saves to the one list
        _sleeves_saved(m)
        got = every(path)
        got[n] = m
        fileio.write_json(_path(path), {k: got[k] for k in sorted(got, key=str.casefold)}, indent=1)
    return every(path)


def delete(name, path=None):
    n = named(name)
    with fileio.folder_lock(_path(path)):
        got = every(path)
        if n not in got:
            raise ValueError("no saved mix named %r" % n)
        lines.refuse_if_named("mix", n, "the mix %r" % n)
        del got[n]
        fileio.write_json(_path(path), got, indent=1)
    return every(path)


def rename(old, new, m, path=None):
    """THE MIX MOVES TO ITS NEW NAME (2026-10-25: a save under a new name had kept the old one beside it): the edited content
    under the new name, the old name gone, one write; a new name already taken, or an old name not saved, refused by name."""
    o, n = named(old), named(new)
    check(m)
    with fileio.folder_lock(_path(path)):
        _sleeves_saved(m)
        got = every(path)
        if o not in got:
            raise ValueError("no saved mix named %r to rename" % o)
        if n != o and n in got:
            raise ValueError("a mix named %r exists already: delete it first, or choose another name" % n)
        if n != o:
            lines.refuse_if_named("mix", o, "the mix %r" % o)
        del got[o]
        got[n] = m
        fileio.write_json(_path(path), {k: got[k] for k in sorted(got, key=str.casefold)}, indent=1)
    return every(path)


# ---------------------------------------------------------------- the arithmetic
def reads(name, path=None):
    """WHAT A MIX'S RUN READS, for the key its reply is kept by (2026-11-04): the mix as saved and each sleeve's rule as its saved strategy states it now,
    every saved line it names expanded - a sleeve replaced or a line it names changed is another run."""
    import indicators as I
    import saved_strategies
    M = every(path).get(name)
    saved = saved_strategies.every()
    return json.dumps([M, {sl["name"]: I.resolve((saved.get(sl["name"]) or {}).get("spec")) for sl in (M or {}).get("sleeves", ())}], sort_keys=True)


def _inv(h):
    """A sleeve's invested share at a close from what its book holds there: 0 flat; a slot book's {key: share}; one book's {.., w}."""
    if not h:
        return 0.0
    if isinstance(h, dict) and "w" in h and "key" in h:
        return abs(float(h["w"]))
    return float(sum(abs(float(x)) for x in h.values()))


def _weights(h):
    """{key: its signed share of the sleeve's value} at a close."""
    if not h:
        return {}
    if isinstance(h, dict) and "w" in h and "key" in h:
        return {h["key"]: float(h["w"])}
    return {k: float(x) for k, x in h.items()}


def sleeve_legs(G, sleeves, a, b):
    """THE MIX'S LEGS from the grid's candle a: every sleeve's trades by the window's end (strategy.window_legs over its account, the fills
    cut there; a trade still held marked where the values end, candle b), each naming its sleeve and the rule whose reads decided it
    (reads_of's rows say the same place), in the order they were entered, the sleeves' order breaking a tie. `sleeves` = [{name, acct,
    rules}] - what the pane's run and a chart's trades both list."""
    return [L for L, _t in _listed_legs(G, sleeves, a, b)]


def _listed_legs(G, sleeves, a, b):
    """sleeve_legs' rows, each with the trade it lists ([(leg, trade)]): the ledger finds a trade's row by the trade itself, never by a key
    two trades could share."""
    import strategy as S
    rows = []
    for sl in sleeves:
        trades = [x["trade"] for x in S.listed(sl["acct"], a)]
        legs = S.window_legs(G, sl["acct"], a, b, "one")              # the same list, row for row (strategy.listed)
        for L, t_ in zip(legs, trades):
            L["sleeve"] = sl["name"]
            L["rule"] = sl["rules"][L["ticker"]]
            rows.append((L, t_))
    return [rows[i] for i in sorted(range(len(rows)), key=lambda i: (rows[i][0]["inIdx"], i))]


def combine(G, sleeves, a, b, reset, borrowing):
    """THE MIX OVER ITS SLEEVES' BOOKS on the grid's candles a..b: `sleeves` = [{name, allocation, acct (strategy.account's reply through
    b), rules (each name the sleeve held -> the place among its rules of the rule that held it)}]. -> (bt (held / eq / legs / a / b /
    sleeves / interest), ledger, {skipped}) - the pane's shapes; a leg names its sleeve and the rule that made it."""
    import strategy as S
    starts, ends = G["starts"], G["ends"]
    N = len(starts)
    n_s = len(sleeves)
    cal = XT.Calendar.xnys()
    V = [sl["acct"]["value"] for sl in sleeves]
    H = [sl["acct"]["held"] for sl in sleeves]
    allocs = [float(sl["allocation"]) for sl in sleeves]
    eq = [None] * N
    base, alloc, k_reset = 1.0, list(allocs), a
    segments = [[a, None, list(allocs)]]                           # [base candle, end candle, the allocations handed at the base]
    vals = [[None] * N for _ in range(n_s)]
    interest_total = 0.0
    eq[a] = 1.0
    for s in range(n_s):
        vals[s][a] = alloc[s]
    yr = 365.25 * 86400 * 1e9
    unit = XT.span_many(cal, starts, reset)[0] if reset != NEVER else None   # the candle of the reset's size holding each candle's start, by the one cut over them all at once: a reset falls on the first candle of a new one
    for k in range(a + 1, b + 1):
        if unit is not None and unit[k] != unit[k - 1]:
            base = eq[k - 1]
            alloc = [x * base for x in allocs]
            k_reset = k - 1
            segments[-1][1] = k - 1
            segments.append([k - 1, None, list(alloc)])
        v_now = []
        for s in range(n_s):
            v0, v1 = V[s][k_reset], V[s][k]
            v_now.append(alloc[s] * (v1 / v0) if (v0 is not None and v1 is not None and v0 > 0) else alloc[s])
            vals[s][k] = v_now[s]
        positions = sum(v_now[s] * _inv(H[s][k]) for s in range(n_s))
        dt = (int(ends[k]) - int(ends[k - 1])) / yr
        cost = borrowing * dt * max(0.0, positions - eq[k - 1])
        base -= cost
        interest_total += cost
        eq[k] = base + sum(v_now[s] - alloc[s] for s in range(n_s))
    segments[-1][1] = b
    held = [None] * N
    for k in range(a, b + 1):
        d = {}
        for s in range(n_s):
            for key, w in _weights(H[s][k]).items():
                d[key] = d.get(key, 0.0) + w * vals[s][k] / eq[k]
        held[k] = {key: w for key, w in d.items() if abs(w) > 1e-15} or S.CASH
    for k in range(b + 1, N):
        eq[k] = eq[b]
        held[k] = held[b]
    # the sleeves' own paths over the window (what each did alone), and their money in the mix
    paths_ = []
    for s in range(n_s):
        v_a = V[s][a]
        own = [None] * N
        for k in range(a, b + 1):
            own[k] = (V[s][k] / v_a) if (v_a and V[s][k] is not None) else None
        paths_.append({"name": sleeves[s]["name"], "allocation": allocs[s], "eq": own, "money": [None if eq[k] is None else (vals[s][k] / eq[k] if vals[s][k] is not None else None) for k in range(N)]})
    # the legs: every sleeve's trades inside the window, each with its sleeve
    rows = _listed_legs(G, sleeves, a, b)
    legs = [L for L, _t in rows]
    leg_at = {id(t_): i for i, (_L, t_) in enumerate(rows)}     # each trade's row in the list, by the trade itself
    # THE LEDGER, exact per reset segment: a sleeve's trades read from each segment's base to its end in units of the sleeve's value
    # there, times the sleeve's allocation of that segment; a part sold later carries its share of the earlier segments' open results
    ev, pnl_by_leg, realized, open_pnl, reached = [], {}, 0.0, 0.0, []   # reached: the trades the sums are made of (the ledger's counts are of them)
    for s in range(n_s):
        acct = sleeves[s]["acct"]
        per_trade = {}                                            # id(trade) -> {"parts": {part index: pnl}, "open": pnl, "trade": t_}
        for (r, e, alloc_seg) in segments:
            seg_win = T.in_window(acct["trades"], acct["closes"], acct["value"], r, e)
            for x in seg_win:
                t_ = x["trade"]
                rec = per_trade.setdefault(id(t_), {"parts": {}, "open": 0.0, "trade": t_, "e0": None})
                f = alloc_seg[s]
                if rec["e0"] is None:
                    rec["e0"] = f * x["e0"]
                for p, res_rel in x["parts"]:
                    j = t_["parts"].index(p)
                    rec["parts"][j] = rec["parts"].get(j, 0.0) + f * res_rel
                if x["open"] is not None:
                    h_e = T.held_share(t_, e)                     # held at the segment's last close (an open result there means some is)
                    later = [j for j, q in enumerate(t_["parts"]) if e < q["b"] <= b]   # sold in a later segment of the window (one sold after the values' end is still held at it)
                    still = h_e - sum(t_["parts"][j]["share"] for j in later)
                    for j in later:
                        rec["parts"][j] = rec["parts"].get(j, 0.0) + f * x["open"] * (t_["parts"][j]["share"] / h_e if h_e > 0 else 0.0)
                    if still > 1e-12 and h_e > 0:
                        rec["open"] += f * x["open"] * (still / h_e)
        for rec in per_trade.values():
            t_ = rec["trade"]
            reached.append(t_)
            k_leg = leg_at[id(t_)]                                # a trade the values reach is listed (in_window over a segment inside a..its end): a miss raises
            side = t_["side"]
            e0 = rec["e0"] if rec["e0"] is not None else 0.0
            k_at = max(t_["a"], a)
            ev.append({"idx": t_["a"], "kind": "buy", "tk": t_["key"], "at": S._ms(G, t_["a"]) if t_["a"] >= 0 else t_["t0"] // 1_000_000, "price": t_["p0"], "leg": k_leg,
                       "carried": t_["a"] <= a, "w": (side * e0 / eq[k_at - 1]) if (k_at - 1 >= a and eq[k_at - 1]) else side * e0, "cost": side * e0, "short": side < 0, "sleeve": sleeves[s]["name"]})
            tot = 0.0
            for j, r_ in sorted(rec["parts"].items()):
                p = t_["parts"][j]
                if p["b"] < a or p["b"] > b:
                    continue
                ev.append({"idx": p["b"], "kind": "sell", "tk": t_["key"], "at": S._ms(G, p["b"]), "price": p["p"], "leg": k_leg, "share": p["share"],
                           "ret": side * (p["p"] / t_["p0"] - 1), "pnl": r_, "book": S._of_book(r_, eq[p["b"]]), "candles": p["b"] - t_["a"], "short": side < 0, "sleeve": sleeves[s]["name"]})
                realized += r_
                tot += r_
            if rec["open"]:
                open_pnl += rec["open"]
                tot += rec["open"]
            pnl_by_leg[k_leg] = tot
    ev.sort(key=lambda e: (-e["idx"], 0 if e["kind"] == "sell" else 1, e["tk"]))
    curve = eq[b] - eq[a]
    ledger = {"ev": ev, "pnl": [pnl_by_leg.get(i, 0.0) for i in range(len(legs))], "realized": realized, "openPnl": open_pnl, "interest": interest_total, "curve": curve,
              "resid": realized + open_pnl - interest_total - curve, **S.ledger_counts(reached, b)}
    bt = {"held": held, "eq": eq, "legs": legs, "a": a, "b": b, "sleeves": paths_, "interest": interest_total, "basket": True}
    return bt, ledger, {"skipped": sum(int(sl["acct"].get("skipped") or 0) for sl in sleeves)}


# ---------------------------------------------------------------- the run


def pair_rules(a, b, n, size, form):
    """THE PAIR'S TWO RULES, plain rules of the language, built from the recipe: `a` held while the line is above its SMA n, `b` while it is below; each decides at a candle's end and fills at the next open."""
    ratio = "close~s%s/%s~/~close~s%s/%s" % (a, size, b, size)
    line = "ln(%s)" % ratio if form == "log" else ratio
    above = {"src": line, "what": "above", "obj": {"src": "sma:%d(%s)" % (n, line)}}
    below = {"src": line, "what": "below", "obj": {"src": "sma:%d(%s)" % (n, line)}}

    def holds(name, buy, sell):
        return RL.encode({"buy": [{"exec": "next_open", "while": [buy]}], "sell": [{"exec": "next_open", "while": [sell]}], "universe": {"list": [name]}, "slots": 1})
    return holds(a, above, below), holds(b, below, above)


def pairs_said(universe):
    """WHAT EVERY PAIR OF A SET COSTS, in the words a menu states it (2026-11-05: S&P 500 was offered with no words): its names and its pairs, each pair an account of its own - no number decides what may be picked."""
    import selection as SEL
    kept = dq._cache(dq._load(), "pairs_said")                              # a fact of a world, read once in it: the menu states every set's at each ask, and a universe's names walk the world's records
    key = json.dumps(universe, sort_keys=True)
    if key not in kept:
        n = len(SEL.universe_names(universe))
        kept[key] = "{:,} names, {:,} pairs".format(n, n * (n - 1) // 2)
    return kept[key]


def sleeves_of(M):
    """WHAT A MIX RUNS: each sleeve its name, its allocation, the rules it is made of and how its books share the money (None: as its rule says): a saved strategy's own, or a pair's two with one account."""
    import indicators as I
    import saved_strategies as _ss
    import selection as SEL
    if "pairs" in M:
        p = M["pairs"]
        names = SEL.universe_names(p["universe"])
        if len(names) < 2:
            raise ValueError("every pair of a set needs two names the world knows: %r" % (p["universe"],))
        ds = dq._load()
        said = lambda t: dq.tickers_of([t], ds)[t]
        pairs = [(a, b) for i, a in enumerate(names) for b in names[i + 1:]]
        return [{"name": "%s / %s" % (said(a), said(b)), "allocation": 1.0 / len(pairs), "specs": list(pair_rules(a, b, p["n"], p["size"], p["form"])), "shares": "one"} for a, b in pairs]
    saved = _ss.every()
    out = []
    for sl in M["sleeves"]:
        R = saved.get(sl["name"])
        if R is None:
            raise ValueError("the mix's sleeve %r is not among the saved strategies" % sl["name"])
        spec = R["spec"]                                          # a saved strategy carries its spec, its rule as the page asks it (saved_strategies)
        rule = RL.decode(I.split_costs(spec)[0])
        if rule.get("holding"):
            raise ValueError("the sleeve %r is a holding: its positions' money inside a mix is not built yet" % sl["name"])
        if not rule.get("universe"):
            raise ValueError("the sleeve %r trades this chart's security alone: a sleeve of a mix names what it trades (a universe or a list)" % sl["name"])
        if not SEL.universe_names(rule["universe"]):
            raise ValueError("the sleeve %r trades a universe holding no name the world knows" % sl["name"])
        out.append({"name": sl["name"], "allocation": float(sl["allocation"]), "specs": [spec], "shares": None})
    return out


def rules_holding(name, books_by_rule):
    """WHICH RULE OF A SLEEVE HOLDS EACH NAME: {name -> the rule's place among the sleeve's rules} from each rule's books (the names it filled).
    A name two rules of one sleeve both fill has no one rule that held it: refused, never guessed."""
    out = {}
    for k, books in enumerate(books_by_rule):
        for tk, fills in books:
            if not fills:
                continue
            if out.get(tk, k) != k:
                raise ValueError("two rules of the sleeve %r both hold %s: a leg would have no one rule that made it" % (name, tk))
            out[tk] = k
    return out


def reads_of(M, of_mix):
    """WHAT A MIX READS: a strategy shows what it read. Each rule's rows as rules.reads says them, a comparison two rules make one unit whose
    rows say their sleeve (its place among the mix's sleeves) and their rule (its place among the sleeve's rules - a leg names the same):
    the SPDN/SPY ratio against its SMA 50 that one sleeve buys below and the other above is one unit; a pair of a set is one sleeve of two
    rules reading one line and one average, so one unit whose rows say which rule holds which side. [unit + rows [{"sleeve", "rule", "side",
    "said"}]]."""
    import indicators as I
    units, at = [], {}
    for i, sl in enumerate(of_mix):
        for k, spec in enumerate(sl["specs"]):
            for u in RL.reads(RL.decode(I.split_costs(spec)[0])):
                key = frozenset(u["lines"]) if len(u["lines"]) > 1 else tuple(u["lines"]) or ("said", u["rows"][0]["said"])
                v = at.get(key)
                if v is None:
                    v = at[key] = dict(u, refs=list(u["refs"]), rows=[])
                    units.append(v)
                v["refs"] += [x for x in u["refs"] if x not in v["refs"]]
                v["rows"] += [dict(r, sleeve=i, rule=k) for r in u["rows"]]
    return units


def own_size(cfg):
    """THE MIX'S OWN CANDLES: the finest its sleeves decide at (strategy.own_size of each sleeve's specs) - its window's end is their last close."""
    import strategy as S
    M = every().get(cfg.get("name") or "")
    if M is None:
        raise ValueError("no saved mix named %r" % (cfg.get("name") or ""))
    check(M)
    owns =[S.own_size({"strategy": "signal", "ticker": "", "spec": spec, "col": spec, "signalExec": "open", "side": "", "res": cfg["res"], "own": None})
            for sl in sleeves_of(M) for spec in sl["specs"]]
    return S.own_res(XT.Calendar.xnys(), owns)


def run(cfg):
    """One request's reply, made (served)."""
    return served(cfg)[1]()


def runs_of(cfg):
    """THE RUNS A MIX IS MADE OF, the saved mix read once: (the mix, its sleeves, [(the sleeve, the config of one of its strategies' runs)]), as
    the ask's window and candles say them (`cfg` normalized). A run's sleeve is that very one of the sleeves beside it (_reply finds it so)."""
    import strategy as S
    name = cfg.get("name") or ""
    M = every().get(name)
    if M is None:
        raise ValueError("no saved mix named %r" % name)
    check(M)
    of_mix = sleeves_of(M)
    return M, of_mix, [(sl, S.normalize({"strategy": "signal", "view": "chart", "t0": int(cfg["t0"]), "t1": int(cfg["t1"]), "ticker": "", "spec": spec, "col": spec, "signalExec": "open", "side": "", "res": cfg["res"], "own": None}))
                       for sl in of_mix for spec in sl["specs"]]


def served(cfg):
    """THE MIX'S REPLY AND THE KEY IT IS KEPT BY (strategy.served, the same shape; `cfg` normalized there): the saved mix's sleeves run by
    the engine through the moment its data reaches (strategy.reads_through: the pane's list and a chart's boxes one run), cut at the window's
    end, accounted together over the window's candles. Kept by the ask, the mix as saved with every sleeve's rule (reads), every sleeve run's own
    key and what the reply reads beside them (strategy.beside_read). -> (key, make)."""
    import derivations as D
    import strategy as S
    name = cfg.get("name") or ""
    M, of_mix, asked = runs_of(cfg)
    res, t0, t1 = cfg["res"], int(cfg["t0"]), int(cfg["t1"])
    cal = XT.Calendar.xnys()
    now = XT.now_ns()
    runs, rkeys, reads_ = [], [], []
    for i_run, (sl, cfg_s) in enumerate(asked):
        D.count(i_run, len(asked))                                            # a first read of every pair counts its runs, and stops on a cancel between them
        rk, (books, halted, own) = S.run_reached(cfg_s, now)   # every sleeve read through the moment its data reaches: the pane's list and a chart's boxes one run (THE TRADES OF A WINDOW ARE THE FILLS BY ITS END)
        runs.append((sl, cfg_s, books, halted, own))
        rkeys.append(rk)
        reads_.append(S._run_reads(S._run_cfg(cfg_s)))
    ds = dq._load()
    spy = S.bench_of(cfg, ds)                                                # THE BENCHMARK (2026-10-25; by its id, 2026-11-10): a security held outright, none when the ask names none
    g0 = XT.back(cal, t0, 2, res if cfg["view"] == "chart" else S.own_res(cal, [o_ for _s, _c, _b, _h, o_ in runs]))   # the pane's at its own candles: none of them cut where the history meets the span
    whole, inside = S.names_read([bk for _sl, _c, books, _h, _o in runs for bk in books], [spy] if spy else [], g0)
    owns = [own for _sl, _c, _b, _h, own in runs]
    own_m = S.own_res(cal, owns)                                             # THE MIX'S OWN CANDLES: the finest of its sleeves'
    res_b = S.book_res(cal, res, owns) if cfg["view"] == "chart" else own_m   # its book's candles: the pane's run its own (its window ends at their last close, strategy.normalize), a chart's trades the finer of those and the chart's (2026-10-24)
    key = ("mix reply", json.dumps(cfg, sort_keys=True, default=str), reads(name), tuple(rkeys),
           S.beside_read(reads_, set(whole) | set(inside) | ({spy} if spy else set()), {res_b} if cfg["view"] == "pane" else {res, res_b}, t1))
    return key, lambda: _reply(cfg, M, name, of_mix, runs, ds, spy, g0, whole, inside, own_m, res_b, res, t0, t1, cal)


def _reply(cfg, M, name, of_mix, runs, ds, spy, g0, whole, inside, own_m, res_b, res, t0, t1, cal):
    """The mix's reply served() keeps, made from its sleeves' runs (served)."""
    import strategy as S
    lines = {}                                                               # a sleeve over the lifelong clusters: the lines its instruments are priced by, as a strategy's own run (strategy._lineage_lines)
    for _sl, c_, _b, _h, _o in runs:
        lines.update(S._lineage_lines(c_) or {})
    G, Gb = S.grids(whole, inside, res, own_m, res_b, g0, int(ds["matrix"]["starts"][0]), t1, lines or None)   # the chart's candles (the view, the pane's span) and the book's (its own over the history, the finer inside the span)
    if cfg["view"] == "pane":
        G = Gb                                                      # the pane's run lives in its own candles (2026-11-07)
    starts, ends = G["starts"], G["ends"]
    if not len(starts):
        raise ValueError("no candles of %s in the window" % XT.words(res))
    a = int(np.searchsorted(starts, t0, side="left")) if cfg["view"] == "chart" else int(np.searchsorted(ends, t0, side="left"))   # the pane: from its own candle closing at t0
    b = int(np.searchsorted(ends, cfg["valued"], side="right")) - 1        # the values' last candle (strategy.normalize)
    if b < a:
        raise ValueError("the window holds no whole candle of %s" % XT.words(res))
    ab, bb = S.window_on(Gb, int(starts[a]), int(ends[b])) if cfg["view"] == "chart" else (int(np.searchsorted(Gb["ends"], t0, side="left")), int(np.searchsorted(Gb["ends"], cfg["valued"], side="right")) - 1)   # the pane's window: from its own close at t0 to its own last close by the window's end (2026-11-07)
    cut = t1                                                                 # THE ONE CUT: every sleeve's trades the fills by the window's end
    words = {}                                                               # what the run calls an instrument that is not a security (a lifelong cluster by its cluster)
    for _sl, c_, books, _h, _o in runs:
        if S._lineage_lines(c_) is not None:
            words.update(S.instrument_words(c_, books))
    head = {"mix": {"name": name, "sleeves": [{"name": sl["name"], "allocation": sl["allocation"]} for sl in of_mix], "reset": M["reset"], "borrowing": M["borrowing"], "pairs": "pairs" in M},
            "reads": reads_of(M, of_mix)}
    notes = []
    sleeves = []
    for sl in of_mix:
        mine = [r for r in runs if r[0] is sl]
        books = [(tk, [f for f in fills if f["t_end"] <= cut]) for _s, _c, bks, _h, _o in mine for tk, fills in bks]
        acct = S.account(Gb, books, len(Gb["starts"]) - 1, sl["shares"] or S._shares_of(mine[0][1]))   # through the grid's end: the values through bb are an account cut there
        sleeves.append({"name": sl["name"], "allocation": float(sl["allocation"]), "acct": acct, "rules": rules_holding(sl["name"], [bks for _s, _c, bks, _h, _o in mine])})
        if cfg["view"] == "chart":
            continue                                                         # a chart's trades: the sleeve's account, nothing of the pane's record
        for _s, _c, _b, halted, _o in mine:
            if halted and halted["at"] <= cut:
                notes.append("%s: the engine stopped at %s: %s" % (sl["name"], XT.wall(halted["at"]), halted["why"]))
        if acct.get("skipped"):
            notes.append("%s: %d signals not taken: no free slot (up to %d names, 1/%d each)" % (sl["name"], acct["skipped"], acct["slots"], acct["slots"]))
    if cfg["view"] == "chart":                                               # A CHART'S RUN CARRIES WHAT A CHART DRAWS: every sleeve's trades inside the window by their moments, the record per candle the pane's
        legs = S.by_moments(sleeve_legs(Gb, sleeves, ab, bb))
        return dict(head, bt={"legs": legs}, res=res, t0=t0 // 1_000_000, t1=t1 // 1_000_000, names=S.run_names(legs, words, [spy] if spy else []))
    bt, ledger, extra = combine(Gb, sleeves, ab, bb, M["reset"], float(M["borrowing"]))
    Nb = len(Gb["starts"])
    benchEq, a0 = S.held_outright(Gb, spy, ab, bb) if spy else ([None] * Nb, None)
    bt["benchEq"] = benchEq
    bt["PF"] = "px"
    bt["dd"] = S.drawdown_tracks(Gb, bt["eq"], ab, bb)
    bt["months"] = S.year_months(Gb["ends"], bt["eq"], bt["held"], bt["legs"], ab, bb)
    bt["ddBench"] = S.drawdown_tracks(Gb, benchEq, a0, bb) if a0 is not None else None
    bt["benchStart"] = a0
    bt["notes"] = notes
    bt["holdings"] = S.holdings(Gb, bt["held"][bb], [(sl["name"], sl["acct"], _weights(sl["acct"]["held"][bb])) for sl in sleeves], bb)   # each held name with the pairs (sleeves) holding it where the values end: each sleeve's own value and held_share must agree
    bt["bookRes"] = res_b
    chk = S.count(bt, Gb, own_m)
    bt, ledger = S.view(bt, Gb, G, ledger)                                   # the record read at the chart's candles
    out = S._slice(bt, a, b)
    out["sleeves"] = [{"name": p["name"], "allocation": p["allocation"], "eq": p["eq"][a:b + 1], "money": p["money"][a:b + 1]} for p in bt["sleeves"]]
    out["interest"] = bt["interest"]
    out["starts"] = (starts[a:b + 1] // 1_000_000).tolist()
    out["ends"] = (ends[a:b + 1] // 1_000_000).tolist()
    valued = int(ends[b]) // 1_000_000                                       # the pane's two moments (strategy._reply): the window's end t1, the values' last close
    return {**head, "bt": out, "ledger": ledger, "instruments": S.by_instrument(out["legs"], ledger["pnl"]), "check": chk, "t0": t0 // 1_000_000, "t1": t1 // 1_000_000,
            "valued": valued, "filledAfter": S.filled_after(out["legs"]), "res": res,
            "label": "mix · " + name, "names": S.run_names(out["legs"], words, [spy] if spy else [])}


# ---------------------------------------------------------------- rigs
def _selftest():
    """The mix by hand on a real calendar (a month boundary inside the window) and constructed books: two sleeves, X bought at 100 on
    candle 1 and sold at 120 on candle 4 in sleeve A, Y bought at 50 on candle 2 and held in sleeve B; allocations 1 and 1 (the positions
    reach twice the equity: borrowing charged on the excess by the days elapsed); the equity, the money in each sleeve, what is held, the
    monthly reset, the ledger reconciled to the curve less the interest; the store's checks."""
    import strategy as S
    fails = []

    def chk(name, cond, note=""):
        print(("PASS  " if cond else "FAIL  ") + name + ("" if cond else "  -- %s" % (note,)))
        if not cond:
            fails.append(name)
    cal = XT.Calendar.xnys()
    dates = [d for d in cal.dates if d >= "2025-01-28"][:7]              # 01-28 .. 02-05: the month turns inside the window
    st = [XT.stretch(cal, d, d) for d in dates]
    starts = np.array([s_ for s_, _e in st], dtype=np.int64)
    ends = np.array([e_ for _s, e_ in st], dtype=np.int64)
    pxX = [100, 100, 110, 115, 120, 120, 120]
    pxY = [50, 50, 50, 52, 54, 55, 56]
    G = {"starts": starts, "ends": ends, "px": {"X": pxX, "Y": pxY}, "o": {"X": pxX, "Y": pxY}}
    F = lambda k, side, p, why="": {"t": int(starts[k]), "t_end": int(starts[k]), "side": side, "qty": 1.0, "price": float(p), "why": why, "res": None}
    acctA = S.account(G, [("X", [F(1, "BUY", 100, "turn"), F(4, "SELL", 120, "turn-exit")])], 6, ("slots", 1))
    acctB = S.account(G, [("Y", [F(2, "BUY", 50, "turn")])], 6, ("slots", 1))
    sleeves = [{"name": "A", "allocation": 1.0, "acct": acctA, "rules": {"X": 0}}, {"name": "B", "allocation": 1.0, "acct": acctB, "rules": {"Y": 0}}]
    # no borrowing, never reset: the mix = 1 + (A - 1) + (B - 1) with A = X / 100 while held then 1.2, B = Y / 50 from candle 2
    bt0, led0, _x = combine(G, sleeves, 0, 6, NEVER, 0.0)
    want0 = [1.0, 1.0, 1.1, 1.15 + 0.04, 1.2 + 0.08, 1.2 + 0.10, 1.2 + 0.12]
    chk("TWO SLEEVES, NO BORROWING, NEVER RESET: the mix's equity = 1 + (A's path - 1) + (B's path - 1) at every close; both names held at candle 3 with their share of the mix; X gone from candle 4",
        all(abs(x - y) < 1e-12 for x, y in zip(bt0["eq"], want0)) and set(bt0["held"][3]) == {"X", "Y"} and abs(bt0["held"][3]["X"] - 1.15 / want0[3]) < 1e-12 and abs(bt0["held"][3]["Y"] - 1.04 / want0[3]) < 1e-12
        and bt0["held"][4] == {"Y": 1.08 / want0[4]} and bt0["held"][0] == S.CASH, (bt0["eq"], bt0["held"][3]))
    chk("THE LEDGER WITH NO INTEREST: X's sale +0.2 (its whole allocation's move), Y open +0.12, realized + open = the curve, residual 0; every event and leg names its sleeve",
        abs(led0["realized"] - 0.2) < 1e-12 and abs(led0["openPnl"] - 0.12) < 1e-12 and abs(led0["resid"]) < 1e-12 and led0["interest"] == 0.0
        and all(e.get("sleeve") in ("A", "B") for e in led0["ev"]) and [L["sleeve"] for L in bt0["legs"]] == ["A", "B"] and [L["rule"] for L in bt0["legs"]] == [0, 0], (led0["realized"], led0["openPnl"], led0["resid"]))
    legs_c = S.by_moments(sleeve_legs(G, sleeves, 0, 6))
    chk("A CHART'S RUN CARRIES WHAT A CHART DRAWS: a mix's chart is answered with the legs the pane's run lists - each naming its sleeve and its rule, in the order they were entered - by their moments, no index into the book's candles",
        legs_c == S.by_moments(bt0["legs"]) and [(L["sleeve"], L["ticker"], L["inT"]) for L in legs_c] == [("A", "X", int(starts[1]) // 1_000_000), ("B", "Y", int(starts[2]) // 1_000_000)]
        and not any("inIdx" in L or "outIdx" in L for L in legs_c), legs_c)
    # borrowing 50 % a year, never reset: at candle 2 the positions are 1.1 + 1.0 = 2.1 against an equity of 1.0 at candle 1 -> interest 0.5 x dt x 1.1
    bt1, led1, _x = combine(G, sleeves, 0, 6, NEVER, 0.5)
    yr = 365.25 * 86400 * 1e9
    dt2 = (int(ends[2]) - int(ends[1])) / yr
    i2 = 0.5 * dt2 * (2.1 - 1.0)
    chk("BORROWING ON THE NET DEBIT: candle 2's interest = the rate x the days elapsed x (positions 2.1 - the equity 1.0 the candle before), taken from the equity; the ledger's interest total; realized + open - interest = the curve",
        abs(bt1["eq"][2] - (1.1 - i2)) < 1e-12 and bt1["interest"] > i2 and abs(led1["resid"]) < 1e-12 and abs(led1["realized"] + led1["openPnl"] - led1["interest"] - (bt1["eq"][6] - 1.0)) < 1e-12, (bt1["eq"][2], 1.1 - i2, led1))
    # a monthly reset: 02-03 is the first candle of February (index 4): the base becomes the equity at candle 3 and each sleeve is handed 1 x that again
    bt2, led2, _x = combine(G, sleeves, 0, 6, "1M", 0.0)
    e3 = want0[3]
    # from candle 4 on: A's money = e3 x (120 / 115), B's money = e3 x (54 / 52) at candle 4 -> equity = e3 + (A - e3) + (B - e3)
    want4 = e3 + e3 * (120 / 115 - 1) + e3 * (54 / 52 - 1)
    chk("A RESET AT THE FIRST CANDLE OF EACH 1M CANDLE (February's first): the base is the equity at the candle before, each sleeve handed its allocation x the base again - the equity at candle 4 by hand; the ledger still reconciles exactly across the reset (a part's result carries its earlier segment's open move)",
        dates[4] >= "2025-02-01" and dates[3] < "2025-02-01" and abs(bt2["eq"][4] - want4) < 1e-12 and abs(led2["resid"]) < 1e-12 and abs(led2["realized"] + led2["openPnl"] - (bt2["eq"][6] - 1.0)) < 1e-12
        and abs(sum(led2["pnl"]) - (bt2["eq"][6] - 1.0)) < 1e-12, (bt2["eq"], want4, led2["resid"]))
    # THE RESET'S UNITS ARE CUT ONCE (2026-11-09): the candle of the reset's size holding each candle's start, by the calendar's one cut over every candle at once -
    # never a cut of one moment per candle (63,150 of them were 1.2 s of a 3.1 s ask, the TQQQ dial at 1h)
    cuts = []
    real_span = XT.span
    try:
        XT.span = lambda *a_, **k_: (cuts.append(1), real_span(*a_, **k_))[1]
        bt3, _l3, _x3 = combine(G, sleeves, 0, 6, "1M", 0.0)
    finally:
        XT.span = real_span
    chk("THE RESET'S UNITS ARE CUT ONCE: the same equity as above, and no cut of one moment per candle", bt3["eq"] == bt2["eq"] and not cuts, (len(cuts), bt3["eq"]))
    chk("EACH SLEEVE'S OWN PATH beside the mix: A = its book alone (1.2 at the end), B = Y / 50; and its money in the mix at each close",
        abs(bt0["sleeves"][0]["eq"][6] - 1.2) < 1e-12 and abs(bt0["sleeves"][1]["eq"][6] - 56 / 50) < 1e-12 and abs(bt0["sleeves"][0]["money"][6] - 1.2 / want0[6]) < 1e-12, bt0["sleeves"])
    # FILLS AFTER THE VALUES' END (THE TRADES OF A WINDOW ARE THE FILLS BY ITS END, the mirror of strategy._rig_one_cut's second scene): the
    # sleeves' accounts hold the fills through candle 6 (the window's end), the values end at candle 4's close (b), a reset inside (a month's
    # first candle, 4). Sleeve A sells X at candle 5 (after the values' end, inside the window) and opens Y at candle 6; B holds Y from candle 2.
    month = XT.size_named(1, "month")
    at_open = lambda k, side, p, why="": dict(F(k, side, p, why), t=int(cal.parts(dates[k])[1]), t_end=int(cal.parts(dates[k])[1]))   # a fill at the session's open, inside its candle (one at the candle's start is at the close before it)
    acctA_ = S.account(G, [("X", [F(1, "BUY", 100, "turn"), at_open(5, "SELL", 120, "turn-exit")]), ("Y", [at_open(6, "BUY", 56, "turn")])], 6, ("slots", 1))
    acctA0 = S.account(G, [("X", [F(1, "BUY", 100, "turn")])], 6, ("slots", 1))                     # the same sleeve without the fills after the values' end
    after_ = [{"name": "A", "allocation": 1.0, "acct": acctA_, "rules": {"X": 0, "Y": 0}}, sleeves[1]]
    alone_ = [{"name": "A", "allocation": 1.0, "acct": acctA0, "rules": {"X": 0}}, sleeves[1]]
    btA, ledA, _x = combine(G, after_, 0, 4, month, 0.0)
    btN, ledN, _x = combine(G, alone_, 0, 4, month, 0.0)
    rowsA = [(L["sleeve"], L["ticker"], L["why"] == "open", L["after"]) for L in btA["legs"]]
    k_x = [k for k, L in enumerate(btA["legs"]) if (L["sleeve"], L["ticker"]) == ("A", "X")]
    k_y = [k for k, L in enumerate(btA["legs"]) if (L["sleeve"], L["ticker"]) == ("A", "Y")]
    k_x0 = [k for k, L in enumerate(btN["legs"]) if (L["sleeve"], L["ticker"]) == ("A", "X")]
    chk("A MIX'S FILLS AFTER ITS VALUES' END: the list (sleeve_legs) holds X sold at candle 5 and Y opened at candle 6, each saying it has a fill after the values' end (B's Y, filled before, says not) - the head's count is theirs",
        sorted(rowsA) == [("A", "X", False, True), ("A", "Y", True, True), ("B", "Y", True, False)] and S.filled_after(btA["legs"]) == 2
        and [(L["sleeve"], L["ticker"], L["inT"]) for L in sleeve_legs(G, after_, 0, 4)] == [(L["sleeve"], L["ticker"], L["inT"]) for L in btA["legs"]], rowsA)
    chk("...THE LEDGER ADDS UP TO THE CURVE AND READS THEM AS THE VALUES DO: X, sold after the values' end, still held at it - its row its open result there, none of its sale realized, no sale in the events; Y's row 0; its counts the trades its sums are made of (2 trades, 2 still open: X and B's Y), the same as the mix without those fills",
        abs(ledA["resid"]) < 1e-12 and len(k_x) == len(k_y) == len(k_x0) == 1 and abs(ledA["pnl"][k_x[0]] - ledN["pnl"][k_x0[0]]) < 1e-12 and ledA["pnl"][k_y[0]] == 0.0
        and abs(ledA["realized"] - ledN["realized"]) < 1e-12 and abs(ledA["openPnl"] - ledN["openPnl"]) < 1e-12 and not [e for e in ledA["ev"] if e["kind"] == "sell"]
        and (ledA["nLegs"], ledA["nOpen"]) == (ledN["nLegs"], ledN["nOpen"]) == (2, 2),
        (ledA["resid"], ledA["pnl"], ledN["pnl"], ledA["realized"], ledA["openPnl"], ledN["openPnl"], ledA["nLegs"], ledA["nOpen"], ledN["nLegs"], ledN["nOpen"]))
    chk("...THE EQUITY AND THE SLEEVES' PATHS ARE THOSE OF THE MIX WITHOUT THE FILLS AFTER THE VALUES' END",
        btA["eq"] == btN["eq"] and [(p_["eq"], p_["money"]) for p_ in btA["sleeves"]] == [(p_["eq"], p_["money"]) for p_ in btN["sleeves"]], (btA["eq"], btN["eq"]))

    # EVERY PAIR OF A SET
    r1, r2 = pair_rules("A@1", "B@1", 50, "1D", "log")
    d1, d2 = RL.decode(r1), RL.decode(r2)
    ln_line = "ln(close~sA@1/1D~/~close~sB@1/1D)"
    chk("A PAIR'S TWO RULES ARE PLAIN RULES: each on its own name, one slot, the next open; one reads the line above its SMA where the other reads it below, the same line and the same average",
        d1["universe"] == {"list": ["A@1"]} and d2["universe"] == {"list": ["B@1"]} and d1["slots"] == d2["slots"] == 1 and d1["buy"][0]["while"][0] == {"src": ln_line, "what": "above", "obj": {"src": "sma:50(%s)" % ln_line}}
        and d2["buy"][0]["while"][0] == d1["sell"][0]["while"][0] and d2["sell"][0]["while"][0] == d1["buy"][0]["while"][0] and d1["buy"][0]["exec"] == d1["sell"][0]["exec"] == "next_open", (d1, d2))
    rr = RL.decode(pair_rules("A@1", "B@1", 50, "1D", "ratio")[0])
    chk("...the other form reads the ratio itself, the first name on top", rr["buy"][0]["while"][0]["src"] == "close~sA@1/1D~/~close~sB@1/1D", rr)
    import indicators as I_
    rng = np.random.default_rng(3)
    pa, pb = np.exp(np.cumsum(rng.normal(0, 0.02, 400))), np.exp(np.cumsum(rng.normal(0, 0.02, 400)))
    sma = lambda v: np.convolve(v, np.ones(50) / 50, "valid")
    lnm, _k, lno = I_.line_machine("ln")
    ln_ab = np.array([lnm.step(float(x))[lno] for x in pa / pb])
    ln_ba = np.array([lnm.step(float(x))[lno] for x in pb / pa])
    up_ab, up_ba = ln_ab[49:] > sma(ln_ab), ln_ba[49:] > sma(ln_ba)
    ar_ab, ar_ba = (pa / pb)[49:] > sma(pa / pb), (pb / pa)[49:] > sma(pb / pa)
    chk("ON THE LOG A PAIR HAS NO TOP: 'A/B above its average' is exactly 'B/A below its average' at every candle of a random pair; on the ratio itself they part (why the log is the default), and the log of what is not above 0 is nothing",
        bool((up_ab == ~up_ba).all()) and bool((ar_ab != ~ar_ba).any()) and lnm.step(None)[lno] is None and lnm.step(0.0)[lno] is None, (int((up_ab != ~up_ba).sum()), int((ar_ab != ~ar_ba).sum())))
    G2 = {"starts": starts, "ends": ends, "px": {"X": pxX, "Y": pxY}, "o": {"X": pxX, "Y": pxY}}
    one = S.account(G2, [("X", [F(1, "BUY", 100, "turn"), F(4, "SELL", 120, "turn-exit")]), ("Y", [F(4, "BUY", 54, "turn")])], 6, "one")
    chk("ONE ACCOUNT, THE MONEY MOVING INSIDE THE PAIR: what X made is what Y is bought with: 1.2 at the switch, then 1.2 x Y / 54",
        abs(one["value"][4] - 1.2) < 1e-12 and abs(one["value"][6] - 1.2 * 56 / 54) < 1e-12, one["value"])
    rXY = rules_holding("X / Y", [[("X", [F(1, "BUY", 100, "turn"), F(4, "SELL", 120, "turn-exit")])], [("Y", [F(4, "BUY", 54, "turn")]), ("X", [])]])
    bp, _lp, _xp = combine(G2, [{"name": "X / Y", "allocation": 0.5, "acct": one, "rules": rXY}, {"name": "X / Z", "allocation": 0.5, "acct": S.account(G2, [("X", [F(1, "BUY", 100, "turn")])], 6, "one"), "rules": {"X": 0}}], 0, 6, NEVER, 0.0)
    chk("...each pair an equal part of the equity: the whole is the two accounts' mean, with no reset", abs(bp["eq"][6] - (0.5 * 1.2 * 56 / 54 + 0.5 * 1.2)) < 1e-12, bp["eq"])
    pairs_ = [{"name": "X / Y", "acct": one}, {"name": "X / Z", "acct": S.account(G2, [("X", [F(1, "BUY", 100, "turn")])], 6, "one")}]
    held_by = lambda k: [(r_["t"], [x["sleeve"] for x in r_["holders"]]) for r_ in S.holdings(G2, bp["held"][k], [(p_["name"], p_["acct"], _weights(p_["acct"]["held"][k])) for p_ in pairs_], k)]
    h3, h4 = sorted(held_by(3)), sorted(held_by(4))
    chk("WHAT THE MIX HOLDS AT A CLOSE, SERVED (2026-12-15, the nightly's 'every pair of a set': XLE shown held by two pairs, one of them already holding QQQ): at candle 3's close X is held by both pairs; X / Y sells X and buys Y at candle 4's OPEN, so at 4's close X is held by X / Z alone and Y by X / Y",
        h3 == [("X", ["X / Y", "X / Z"])] and h4 == [("X", ["X / Z"]), ("Y", ["X / Y"])], (h3, h4))
    try:
        rules_holding("X / X", [[("X", [F(1, "BUY", 100, "turn")])], [("X", [F(2, "BUY", 110, "turn")])]])
        both = None
    except ValueError as e_:
        both = str(e_)
    chk("A LEG NAMES THE RULE THAT MADE IT: in a pair's one account X's legs are the first rule's, Y's the second's (a rule's book of a name it never filled holds nothing); a name two rules of one sleeve both fill is refused, never guessed",
        rXY == {"X": 0, "Y": 1} and sorted((L["ticker"], L["sleeve"], L["rule"]) for L in bp["legs"]) == [("X", "X / Y", 0), ("X", "X / Z", 0), ("Y", "X / Y", 1)] and both is not None and "both hold X" in both, (rXY, [(L["ticker"], L["rule"]) for L in bp["legs"]], both))
    was_names, was_load = None, dq._load
    import selection as SEL_
    was_names = SEL_.universe_names
    try:
        SEL_.universe_names = lambda u: ["A@1", "B@1", "C@1", "D@1"]
        hand = {"by_t": {t: {"t": t, "holder": True, "label": t[0]} for t in ("A@1", "B@1", "C@1", "D@1")}}
        dq._load = lambda: hand
        SL = sleeves_of({"pairs": {"universe": {"kind": "sectorfunds"}, "n": 50, "size": "1D", "form": "log"}, "reset": "1M", "borrowing": 0})
        chk("EVERY PAIR OF A SET STATES ITS COST: a set of 4 says its names and its 6 pairs, the count the mix then runs", pairs_said({"kind": "sectorfunds"}) == "4 names, 6 pairs" and len(SL) == 6, pairs_said({"kind": "sectorfunds"}))
        SEL_.universe_names = lambda u: ["n%d" % k for k in range(524)]
        chk("the cost's words at a set a person cannot afford by accident: 524 names are 137,026 pairs; a set asked again is the world's answer, not walked twice", pairs_said({"kind": "sp500"}) == "524 names, 137,026 pairs" and pairs_said({"kind": "sectorfunds"}) == "4 names, 6 pairs", pairs_said({"kind": "sp500"}))
        chk("A SET OF 4 IS 6 PAIRS, EACH A SLEEVE: named by its two tickers, an equal part, two rules, one account", [s["name"] for s in SL] == ["A / B", "A / C", "A / D", "B / C", "B / D", "C / D"] and all(abs(s["allocation"] - 1 / 6) < 1e-12 and len(s["specs"]) == 2 and s["shares"] == "one" for s in SL), SL[:1])
    finally:
        SEL_.universe_names, dq._load = was_names, was_load

    def refused(fn):
        try:
            fn()
            return False
        except ValueError:
            return True
    good_p = {"pairs": {"universe": {"kind": "sectorfunds"}, "n": 50, "size": "1D", "form": "log"}, "reset": "1M", "borrowing": 0}
    chk("EVERY PAIR'S RECIPE: a universe or at least two names, an SMA of at least 2 candles, a size, a form; sleeves and pairs never both", check(good_p) == good_p and all(refused(lambda p_=p_: check(dict(good_p, pairs=dict(good_p["pairs"], **p_)))) for p_ in ({"universe": {"kind": "nope"}}, {"universe": {"list": ["A"]}}, {"n": 1}, {"form": "nope"}, {"size": "nope"}))
        and refused(lambda: check(dict(good_p, sleeves=[{"name": "a", "allocation": 1}]))), good_p)
    chk("A MIX IS CHECKED: no sleeves, a sleeve without its allocation, an allocation of 0, a reset that is no size, a negative borrowing - refused by name; the whole accepted (a size, or never)",
        refused(lambda: check({"sleeves": [], "reset": "1M", "borrowing": 0.06})) and refused(lambda: check({"sleeves": [{"name": "a"}], "reset": "1M", "borrowing": 0.06}))
        and refused(lambda: check({"sleeves": [{"name": "a", "allocation": 0}], "reset": "1M", "borrowing": 0.06})) and refused(lambda: check({"sleeves": [{"name": "a", "allocation": 1}], "reset": "month", "borrowing": 0.06}))
        and refused(lambda: check({"sleeves": [{"name": "a", "allocation": 1}], "reset": NEVER, "borrowing": -1})) and check({"sleeves": [{"name": "a", "allocation": 1.5}], "reset": NEVER, "borrowing": 0}) is not None
        and check({"sleeves": [{"name": "a", "allocation": 1}], "reset": "1W", "borrowing": 0}) is not None)
    import scratch
    from pathlib import Path
    with scratch.block() as td:
        import saved_strategies as SS_store
        p = Path(td) / "mixes.json"
        strat_was = SS_store.PATH
        SS_store.PATH = Path(td) / "sleeves.json"
        SS_store.PATH.write_text(json.dumps({"ibs reversion": {"spec": "rule:x"}, "bear": {"spec": "rule:x"}}), encoding="utf-8")
        m = {"sleeves": [{"name": "ibs reversion", "allocation": 1.0}, {"name": "bear", "allocation": 0.5}], "reset": "1M", "borrowing": 0.06}
        save("sector leaders", m, p)
        got = every(p)
        m2 = dict(m, borrowing=0.05)
        moved = rename("sector leaders", "sector leaders 2", m2, p)
        save("other", m, p)
        chk("THE STORE: a mix saved under its name, read back whole; RENAMED it moves - the edited content under the new name, the old gone - in one write; a rename onto a saved name, or of a mix not saved, refused by name; deleted by name; a nameless save refused",
            got == {"sector leaders": m} and moved == {"sector leaders 2": m2} and refused(lambda: rename("sector leaders 2", "other", m2, p)) and refused(lambda: rename("nobody", "x", m2, p))
            and delete("sector leaders 2", p) == {"other": m} and delete("other", p) == {} and refused(lambda: save("", m, p)), (got, moved))
        chk("A MIX NAMES SAVED STRATEGIES: a sleeve not saved is refused at the save and at a rename, in its name", "nobody" in str(refused(lambda: save("x", dict(m, sleeves=[{"name": "nobody", "allocation": 1.0}]), p)))
            or refused(lambda: save("x", dict(m, sleeves=[{"name": "nobody", "allocation": 1.0}]), p)) and "x" not in every(p))
        SS_store.PATH = strat_was
        import lines as LN
        import saved_strategies as SS
        pl, ps, pm = Path(td) / "lines.json", Path(td) / "strategies.json", Path(td) / "mix.json"
        rec = lambda spec: {"lines": {"hand": {"spec": spec, "words": "hand", "holes": [{"hole": "n", "words": "candles", "usual": 2}]}}, "removed": []}
        row = {"exec": "next_open", "while": [{"src": "$hand:2", "what": "above", "obj": {"num": 0}}]}
        spec_ = RL.encode({"buy": [row], "sell": [row]})
        pl.write_text(json.dumps(rec("sum:{n}(flow)")), encoding="utf-8")
        ps.write_text(json.dumps({sl_["name"]: {"spec": spec_} for sl_ in m["sleeves"]}), encoding="utf-8")
        was = LN.PATH, SS.PATH
        LN.PATH, SS.PATH = pl, ps
        try:
            save("hand", m, pm)
            r0 = reads("hand", pm)
            pl.write_text(json.dumps(rec("sum:{n}(dollars)")), encoding="utf-8")
            r1 = reads("hand", pm)
        finally:
            LN.PATH, SS.PATH = was
        chk("WHAT A MIX'S RUN READS moves with a saved line a sleeve names (the key its reply is kept by: a changed definition is another run)", r0 != r1 and "$" not in r0, (r0, r1))
    # WHAT A MIX READS (2026-11-06): two sleeves reading one comparison are one unit, each row saying its sleeve; another comparison its own; a mix of every pair none
    RA = "close~sSPDN@x/1D~/~close~sSPY@x/1D"
    sp_a = RL.encode({"buy": [{"while": [{"src": RA, "what": "below", "obj": {"src": "sma:50(" + RA + ")"}}], "exec": "next_open"}], "sell": [{"while": [{"src": RA, "what": "above", "obj": {"src": "sma:50(" + RA + ")"}}], "exec": "next_open"}]})
    sp_b = RL.encode({"buy": [{"while": [{"src": RA, "what": "above", "obj": {"src": "sma:50(" + RA + ")"}}, {"src": "sum:21(flow)", "what": "above", "obj": {"num": 0}}], "exec": "next_open"}], "sell": [{"while": [{"src": RA, "what": "below", "obj": {"src": "sma:50(" + RA + ")"}}], "exec": "next_open"}]})
    R_ = reads_of({"sleeves": []}, [{"name": "a", "specs": [sp_a]}, {"name": "b", "specs": [sp_b]}])
    chk("WHAT A MIX READS: the ratio against its SMA 50 that one sleeve buys below and the other above is one unit, its four rows each saying its sleeve and its rule; the other sleeve's net flow its own unit",
        len(R_) == 2 and [(r["sleeve"], r["rule"], r["side"]) for r in R_[0]["rows"]] == [(0, 0, "buy"), (0, 0, "sell"), (1, 0, "buy"), (1, 0, "sell")] and R_[1]["lines"] == ["sum:21(flow)"] and [r["sleeve"] for r in R_[1]["rows"]] == [1], R_)
    RP = reads_of({"pairs": {}}, [{"name": "A / B", "specs": [RL.encode(d1), RL.encode(d2)]}])           # the pair A / B built above: its two rules
    lnAB = "ln(close~sA@1/1D~/~close~sB@1/1D)"
    chk("WHAT EVERY PAIR OF A SET READS: one unit a pair - its one line and its one average, never the mirrored line with an average of its own - its rows the two rules': the first name's in while above, the second's in while below; in the fewest words",
        len(RP) == 1 and RP[0]["lines"] == [lnAB, "sma:50(%s)" % lnAB] and RP[0]["short"] == ["ln(A \u00f7 B)", "its SMA 50"]
        and [(r["sleeve"], r["rule"], r["side"], r["rel"]) for r in RP[0]["rows"]] == [(0, 0, "buy", "above"), (0, 0, "sell", "below"), (0, 1, "buy", "below"), (0, 1, "sell", "above")], [(u["lines"], u["short"], [(r["sleeve"], r["rule"], r["side"], r["rel"]) for r in u["rows"]]) for u in RP])
    print("RESULT:", "ALL PASS" if not fails else "%d FAIL" % len(fails))
    return not fails


if __name__ == "__main__":
    sys.exit(0 if _selftest() else 1)
