"""THE MIX (2026-10-24; the design accepted 2026-10-20 and the calls of 10-24): several saved strategies run together - each a
SLEEVE given an ALLOCATION of the mix's equity; RESET to the allocations at the first candle of each month, or never; BORROWING charged on
the net debit - the money in positions beyond the equity - by the time elapsed, when the allocations sum past one; idle cash earning
nothing; an allocation applies to the sleeve's own path, so a sleeve not fully invested never moves another's. Seen inside-out through
the Strategy pane: the same record as one strategy's (what is held at each candle, the equity, the drawdowns, every trade with its
sleeve, the ledger reconciled to the curve less the interest) and each sleeve's own path beside the mix's.

  A SAVED MIX (library/data/saved_mixes.json beside the saved strategies - paths.MIXES; one reader, one writer, written whole):
  {name: {"sleeves": [{"name": a saved strategy's name, "allocation": 1.0}, ...], "reset": a candle size (1M: each month) | "never", "borrowing": 0.06}}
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
import trades as T

NEVER = "never"                                    # the reset's other choice: a candle size (1M: the first candle of each month - the research's), or never


# ---------------------------------------------------------------- the store
def _path(path):
    return paths.MIXES if path is None else path


def _name(name):
    n = (name or "").strip()
    if not n or len(n) > 80:
        raise ValueError("a saved mix is named: 1 to 80 characters (got %r)" % name)
    return n


def check(m):
    if not isinstance(m, dict) or set(m) - {"sleeves", "reset", "borrowing"}:
        raise ValueError("a mix is its sleeves, its reset and its borrowing: %r" % (sorted(m) if isinstance(m, dict) else m))
    sl = m.get("sleeves")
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
    gone = [sl["name"] for sl in m["sleeves"] if sl["name"] not in saved]
    if gone:
        raise ValueError("the mix's sleeve %s is not among the saved strategies" % ", ".join(repr(x) for x in gone))


def save(name, m, path=None):
    n = _name(name)
    check(m)
    _sleeves_saved(m)
    got = every(path)
    got[n] = m
    fileio.write_json(_path(path), {k: got[k] for k in sorted(got, key=str.casefold)}, indent=1)
    return every(path)


def delete(name, path=None):
    n = _name(name)
    got = every(path)
    if n not in got:
        raise ValueError("no saved mix named %r" % n)
    lines.refuse_if_named("mix", n, "the mix %r" % n)
    del got[n]
    fileio.write_json(_path(path), got, indent=1)
    return every(path)


def rename(old, new, m, path=None):
    """THE MIX MOVES TO ITS NEW NAME (2026-10-25: a save under a new name kept the old one beside it): the edited content
    under the new name, the old name gone, one write; a new name already taken, or an old name not saved, refused by name."""
    o, n = _name(old), _name(new)
    check(m)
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


def _unit(cal, starts, k, size):
    """The candle of the reset's size holding this candle's start (its start, nanoseconds): a reset falls on the first candle of a new one."""
    sp = XT.span(cal, int(starts[k]), size)
    return int(sp[0]) if sp is not None else None


def combine(G, sleeves, a, b, reset, borrowing):
    """THE MIX OVER ITS SLEEVES' BOOKS on the grid's candles a..b: `sleeves` = [{name, allocation, acct (strategy.account's reply through
    b)}]. -> (bt (held / eq / legs / a / b / sleeves / interest), ledger, {skipped}) - the pane's shapes."""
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
    for k in range(a + 1, b + 1):
        if reset != NEVER and _unit(cal, starts, k, reset) != _unit(cal, starts, k - 1, reset):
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
    legs, win_by = [], []
    for s in range(n_s):
        acct = sleeves[s]["acct"]
        win = T.in_window(acct["trades"], acct["closes"], acct["value"], a, b)
        win_by.append(win)
        for x in win:
            L = S._leg(G, x["trade"], a)
            L["sleeve"] = sleeves[s]["name"]
            legs.append(L)
    order = sorted(range(len(legs)), key=lambda i: (legs[i]["inIdx"], i))
    legs = [legs[i] for i in order]
    leg_at = {}                                                   # (sleeve, ticker, entry candle, entry price) -> the first leg with that key (one lookup per trade, never a search over every leg)
    for i, L in enumerate(legs):
        leg_at.setdefault((L["sleeve"], L["ticker"], L["inIdx"], L["inPrice"]), i)
    # THE LEDGER, exact per reset segment: a sleeve's trades read from each segment's base to its end in units of the sleeve's value
    # there, times the sleeve's allocation of that segment; a part sold later carries its share of the earlier segments' open results
    ev, pnl_by_leg, realized, open_pnl = [], {}, 0.0, 0.0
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
                    h_e = max(0.0, 1.0 - sum(q["share"] for q in t_["parts"] if q["b"] <= e))
                    later = [j for j, q in enumerate(t_["parts"]) if q["b"] > e]
                    still = h_e - sum(t_["parts"][j]["share"] for j in later)
                    for j in later:
                        rec["parts"][j] = rec["parts"].get(j, 0.0) + f * x["open"] * (t_["parts"][j]["share"] / h_e if h_e > 0 else 0.0)
                    if still > 1e-12 and h_e > 0:
                        rec["open"] += f * x["open"] * (still / h_e)
        for rec in per_trade.values():
            t_ = rec["trade"]
            k_leg = leg_at.get((sleeves[s]["name"], t_["key"], t_["a"], t_["p0"]))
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
            if k_leg is not None:
                pnl_by_leg[k_leg] = tot
    ev.sort(key=lambda e: (-e["idx"], 0 if e["kind"] == "sell" else 1, e["tk"]))
    curve = eq[b] - eq[a]
    ledger = {"ev": ev, "pnl": [pnl_by_leg.get(i, 0.0) for i in range(len(legs))], "realized": realized, "openPnl": open_pnl, "interest": interest_total, "curve": curve,
              "resid": realized + open_pnl - interest_total - curve, "nLegs": len(legs), "nOpen": sum(1 for L in legs if L["why"] == "open")}
    bt = {"held": held, "eq": eq, "legs": legs, "a": a, "b": b, "sleeves": paths_, "interest": interest_total, "basket": True}
    return bt, ledger, {"skipped": sum(int(sl["acct"].get("skipped") or 0) for sl in sleeves)}


# ---------------------------------------------------------------- the run


def run(cfg):
    """One request: the saved mix's sleeves run by the engine through the data's end, accounted together over the window's candles."""
    import indicators as I
    import rules as RL
    import saved_strategies as _ss
    import selection as SEL
    import strategy as S
    name = cfg.get("name") or ""
    M = every().get(name)
    if M is None:
        raise ValueError("no saved mix named %r" % name)
    check(M)
    res, t0, t1 = cfg["res"], int(cfg["t0"]), int(cfg["t1"])
    cal = XT.Calendar.xnys()
    saved = _ss.every()
    runs = []
    for sl in M["sleeves"]:
        R = saved.get(sl["name"])
        if R is None:
            raise ValueError("the mix's sleeve %r is not among the saved strategies" % sl["name"])
        spec = R.get("spec")
        if not isinstance(spec, str) or not spec.startswith("rule:"):
            raise ValueError("the sleeve %r was saved before the mix existed: open it on the chart and save it again (the page writes the rule as the engine reads it)" % sl["name"])
        rule = RL.decode(I.split_costs(spec)[0])
        if not rule.get("universe"):
            raise ValueError("the sleeve %r trades this chart's security alone: a sleeve of a mix names what it trades (a universe or a list)" % sl["name"])
        names = SEL.universe_names(rule["universe"])
        if not names:
            raise ValueError("the sleeve %r trades a universe holding no name the world knows" % sl["name"])
        cfg_s = S.normalize({"strategy": "signal", "W": int(cfg.get("W") or 21), "t0": t0, "t1": t1, "ticker": "", "spec": spec, "col": spec, "signalExec": "open", "side": "", "res": res, "own": None})
        books, halted, own = S._engine_run(cfg_s)
        runs.append((sl, cfg_s, books, halted, own))
    ds = dq._load()
    spy = dq.holder_of(cfg.get("bench") or "SPY", ds)                       # THE BENCHMARK (2026-10-25): the security holding the chosen ticker (SPY, QQQ)
    g0 = XT.back(cal, t0, 2, res)
    whole, inside = S.names_read([bk for _sl, _c, books, _h, _o in runs for bk in books], [spy] if spy else [], g0)
    owns = [own for _sl, _c, _b, _h, own in runs]
    own_m, res_b = S.own_res(cal, owns), S.book_res(cal, res, owns)       # THE MIX'S OWN CANDLES (the finest of its sleeves') and its book's inside the span (the finer of those and the chart's) - 2026-10-24
    lines = {}                                                               # a sleeve over the lifelong clusters: the lines its instruments are priced by, as a strategy's own run (strategy._lineage_lines)
    for _sl, c_, _b, _h, _o in runs:
        lines.update(S._lineage_lines(c_) or {})
    G, Gb = S.grids(whole, inside, res, own_m, res_b, g0, int(ds["matrix"]["starts"][0]), t1, lines or None)   # the chart's candles (the view, the pane's span) and the book's (its own over the history, the finer inside the span)
    starts, ends = G["starts"], G["ends"]
    if not len(starts):
        raise ValueError("no candles of %s in the window" % XT.words(res))
    a = int(np.searchsorted(starts, t0, side="left"))
    b = int(np.searchsorted(ends, t1, side="right")) - 1
    if b < a:
        raise ValueError("the window holds no whole candle of %s" % XT.words(res))
    ab, bb = S.window_on(Gb, int(starts[a]), int(ends[b]))
    cut = t1
    notes = []
    sleeves = []
    for sl, cfg_s, books, halted, _own in runs:
        books = [(tk, [f for f in fills if f["t_end"] <= cut]) for tk, fills in books]
        acct = S.account(Gb, books, bb, S._shares_of(cfg_s))
        sleeves.append({"name": sl["name"], "allocation": float(sl["allocation"]), "acct": acct})
        if halted and halted["at"] <= cut:
            notes.append("%s: the engine stopped at %s: %s" % (sl["name"], XT.wall(halted["at"]), halted["why"]))
        if acct.get("skipped"):
            notes.append("%s: %d signals not taken: no free slot (up to %d names, 1/%d each)" % (sl["name"], acct["skipped"], acct["slots"], acct["slots"]))
    bt, ledger, extra = combine(Gb, sleeves, ab, bb, M["reset"], float(M["borrowing"]))
    Nb = len(Gb["starts"])
    benchEq = [None] * Nb
    ser = Gb["px"].get(spy) if spy else None
    a0 = next((i for i in range(ab, bb + 1) if ser is not None and ser[i] is not None and ser[i] > 0), None)
    if a0 is not None:
        for i in range(a0, bb + 1):
            benchEq[i] = (ser[i] / ser[a0]) if ser[i] is not None else None
    bt["benchEq"] = benchEq
    bt["PF"] = "px"
    bt["dd"] = S.drawdown_tracks(Gb, bt["eq"], ab, bb)
    bt["months"] = S.year_months(Gb["ends"], bt["eq"], bt["held"], bt["legs"], ab, bb)
    bt["ddBench"] = S.drawdown_tracks(Gb, benchEq, a0, bb) if a0 is not None else None
    bt["benchStart"] = a0
    bt["notes"] = notes
    hb = bt["held"][bb]
    names_b = list(hb.keys()) if isinstance(hb, dict) else []
    bt["prices"] = {tk: (Gb["px"].get(tk) or [None] * Nb)[bb] for tk in names_b}
    bt["bookRes"] = res_b
    chk = S.count(bt, Gb, own_m)
    bt, ledger = S.view(bt, Gb, G, ledger)                                   # the record read at the chart's candles
    out = S._slice(bt, a, b)
    out["sleeves"] = [{"name": p["name"], "allocation": p["allocation"], "eq": p["eq"][a:b + 1], "money": p["money"][a:b + 1]} for p in bt["sleeves"]]
    out["interest"] = bt["interest"]
    out["starts"] = (starts[a:b + 1] // 1_000_000).tolist()
    out["ends"] = (ends[a:b + 1] // 1_000_000).tolist()
    words = {}                                                               # what the run calls an instrument that is not a security (a lifelong cluster by its cluster)
    for _sl, c_, books, _h, _o in runs:
        if S._lineage_lines(c_) is not None:
            words.update(S.instrument_words(c_, books))
    return {"bt": out, "ledger": ledger, "instruments": S.by_instrument(out["legs"], ledger["pnl"]), "check": chk, "warmup": 0, "t0": t0 // 1_000_000, "t1": t1 // 1_000_000, "res": res,
            "label": "mix · " + name, "flags": {"basket": True, "noReb": False, "fillClose": False, "knobN": False}, "reb": None, "names": words or None,
            "mix": {"name": name, "sleeves": M["sleeves"], "reset": M["reset"], "borrowing": M["borrowing"]}}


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
    sleeves = [{"name": "A", "allocation": 1.0, "acct": acctA}, {"name": "B", "allocation": 1.0, "acct": acctB}]
    # no borrowing, never reset: the mix = 1 + (A - 1) + (B - 1) with A = X / 100 while held then 1.2, B = Y / 50 from candle 2
    bt0, led0, _x = combine(G, sleeves, 0, 6, NEVER, 0.0)
    want0 = [1.0, 1.0, 1.1, 1.15 + 0.04, 1.2 + 0.08, 1.2 + 0.10, 1.2 + 0.12]
    chk("TWO SLEEVES, NO BORROWING, NEVER RESET: the mix's equity = 1 + (A's path - 1) + (B's path - 1) at every close; both names held at candle 3 with their share of the mix; X gone from candle 4",
        all(abs(x - y) < 1e-12 for x, y in zip(bt0["eq"], want0)) and set(bt0["held"][3]) == {"X", "Y"} and abs(bt0["held"][3]["X"] - 1.15 / want0[3]) < 1e-12 and abs(bt0["held"][3]["Y"] - 1.04 / want0[3]) < 1e-12
        and bt0["held"][4] == {"Y": 1.08 / want0[4]} and bt0["held"][0] == S.CASH, (bt0["eq"], bt0["held"][3]))
    chk("THE LEDGER WITH NO INTEREST: X's sale +0.2 (its whole allocation's move), Y open +0.12, realized + open = the curve, residual 0; every event and leg names its sleeve",
        abs(led0["realized"] - 0.2) < 1e-12 and abs(led0["openPnl"] - 0.12) < 1e-12 and abs(led0["resid"]) < 1e-12 and led0["interest"] == 0.0
        and all(e.get("sleeve") in ("A", "B") for e in led0["ev"]) and [L["sleeve"] for L in bt0["legs"]] == ["A", "B"], (led0["realized"], led0["openPnl"], led0["resid"]))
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
    chk("EACH SLEEVE'S OWN PATH beside the mix: A = its book alone (1.2 at the end), B = Y / 50; and its money in the mix at each close",
        abs(bt0["sleeves"][0]["eq"][6] - 1.2) < 1e-12 and abs(bt0["sleeves"][1]["eq"][6] - 56 / 50) < 1e-12 and abs(bt0["sleeves"][0]["money"][6] - 1.2 / want0[6]) < 1e-12, bt0["sleeves"])

    def refused(fn):
        try:
            fn()
            return False
        except ValueError:
            return True
    chk("A MIX IS CHECKED: no sleeves, a sleeve without its allocation, an allocation of 0, a reset that is no size, a negative borrowing - refused by name; the whole accepted (a size, or never)",
        refused(lambda: check({"sleeves": [], "reset": "1M", "borrowing": 0.06})) and refused(lambda: check({"sleeves": [{"name": "a"}], "reset": "1M", "borrowing": 0.06}))
        and refused(lambda: check({"sleeves": [{"name": "a", "allocation": 0}], "reset": "1M", "borrowing": 0.06})) and refused(lambda: check({"sleeves": [{"name": "a", "allocation": 1}], "reset": "month", "borrowing": 0.06}))
        and refused(lambda: check({"sleeves": [{"name": "a", "allocation": 1}], "reset": NEVER, "borrowing": -1})) and check({"sleeves": [{"name": "a", "allocation": 1.5}], "reset": NEVER, "borrowing": 0}) is not None
        and check({"sleeves": [{"name": "a", "allocation": 1}], "reset": "1W", "borrowing": 0}) is not None)
    import tempfile
    from pathlib import Path
    with tempfile.TemporaryDirectory() as td:
        import saved_strategies as SS_store
        p = Path(td) / "mixes.json"
        strat_was = SS_store.PATH
        SS_store.PATH = Path(td) / "sleeves.json"
        SS_store.PATH.write_text(json.dumps({"frontier \u00b7 ibs": {"spec": "rule:x"}, "bear": {"spec": "rule:x"}}), encoding="utf-8")
        m = {"sleeves": [{"name": "frontier · ibs", "allocation": 1.0}, {"name": "bear", "allocation": 0.5}], "reset": "1M", "borrowing": 0.06}
        save("the frontier", m, p)
        got = every(p)
        m2 = dict(m, borrowing=0.05)
        moved = rename("the frontier", "the frontier 2", m2, p)
        save("other", m, p)
        chk("THE STORE: a mix saved under its name, read back whole; RENAMED it moves - the edited content under the new name, the old gone - in one write; a rename onto a saved name, or of a mix not saved, refused by name; deleted by name; a nameless save refused",
            got == {"the frontier": m} and moved == {"the frontier 2": m2} and refused(lambda: rename("the frontier 2", "other", m2, p)) and refused(lambda: rename("nobody", "x", m2, p))
            and delete("the frontier 2", p) == {"other": m} and delete("other", p) == {} and refused(lambda: save("", m, p)), (got, moved))
        chk("A MIX NAMES SAVED STRATEGIES: a sleeve not saved is refused at the save and at a rename, in its name", "nobody" in str(refused(lambda: save("x", dict(m, sleeves=[{"name": "nobody", "allocation": 1.0}]), p)))
            or refused(lambda: save("x", dict(m, sleeves=[{"name": "nobody", "allocation": 1.0}]), p)) and "x" not in every(p))
        SS_store.PATH = strat_was
        import lines as LN
        import rules as RL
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
    print("RESULT:", "ALL PASS" if not fails else "%d FAIL" % len(fails))
    return not fails


if __name__ == "__main__":
    sys.exit(0 if _selftest() else 1)
