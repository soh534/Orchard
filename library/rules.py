"""THE RULE LAYER: a strategy is a BUY rule and a SELL rule written in what the chips on the chart can say.

THE LANGUAGE. A rule is a list of LINES; the lines are alternatives (OR). A line is at most one EVENT and any number of CONDITIONS,
all of which must hold (AND); any condition can be negated (NOT). Every and/or/not combination can be written this way.

  rule  = {"buy": [line, ...], "sell": [line, ...], "exec": "open" | "close"}
  line  = {"on": event | None, "if": [cond, ...]}
  event = {"src": <a swings chip's spec, e.g. "swingswig:2b">, "ev": "upturn" | "downturn" | "breakup" | "breakdown"}
  cond  = {"l": operand, "op": ">" | "<" | ">=" | "<=", "r": operand, "not": bool}      a value against a value or a number
        | {"fact": "lost" | "paid", "not": bool}                                          the strategy's own last closed trade
        | {"evfact": "delay", "op": ..., "r": number, "not": bool}                        a fact of the line's own event
  operand = {"price": "close"} | {"src": <any chip's spec>, "col": <column, for a chip with several>} | {"num": x}

THE VOCABULARY. Each kind of chip declares what it can say (SOURCES below): a swings chip says EVENTS - each one a resting order
with its own fill price, the same orders the swing turn and swing break chips trade on, computed by the same functions - and any
line-like chip says a VALUE per bar. A new kind of chip joins the language by declaring its words here; nothing else changes.

THE TIMING LAW (no look-ahead, only what is implementable): a value is read AS KNOWN AT THE PREVIOUS CLOSE. An
event is a resting order: it fills at its level, or at the open when the bar opens through it (the IBKR way), on the bar it happens.
A line with NO event has no price of its own: it is judged on the previous close and acts at this bar's open ("exec": "open"), or -
with "exec": "close" - judged on this bar's close and filled at that close (a market-on-close order; the Signal test's two fills).
Such a line is LEVEL-triggered, as the Signal test is: flat and true -> buy; long and true -> sell.

Long only in this version. Pure: (rule, candles) -> fills; no I/O, no state outside the call.
Run the rigs: python library/rules.py --selftest
"""
import sys

import indicators as I
import readers as _rd
import swings as _sw

OPS = {">": lambda a, b: a > b, "<": lambda a, b: a < b, ">=": lambda a, b: a >= b, "<=": lambda a, b: a <= b}
SWING_EVENTS = ("upturn", "downturn", "breakup", "breakdown")
EVENT_FACTS = ("delay",)
TRADE_FACTS = ("lost", "paid")


# ---------------------------------------------------------------- the vocabulary: what each kind of chip can say ---
def _swing_words(spec, cands):
    """A swings chip's words: its four EVENTS as {bar: (fill price, facts)} - the very orders the swing turn and swing break
    chips trade on (swings.turn_events / swings.break_events over the same zigzag) - so a rule built from them can be held to those chips
    trade for trade. facts: delay = bars from the pivot to the bar that confirmed it (a turn) / from the broken pivot's
    confirmation to the break (a break)."""
    name, ps, _u = I.parse_spec(spec)
    q = _sw.parse(name)
    if q["entry"] != "swings":
        raise ValueError(f"a rule's swing source is a swings chip, not {spec!r}")
    k, unit, H, L, cl, opens, hasHL = _sw.inputs(q, ps, cands)[:7]
    if k == 0:
        raise ValueError("auto k is not in the rule layer yet")
    thr = [(v * k if v is not None else None) for v in unit] if unit is not None else k / 100.0
    sw = _sw.lines(H, L, thr)
    traw, tfills = _sw.turn_events(sw, cl, opens)
    braw, bfills = _sw.break_events(sw, cl, opens, H, L)
    conf = {v["conf"]: v for v in sw["piv"]}
    ev = {w: {} for w in SWING_EVENTS}
    for i, px in tfills.items():
        v = conf[i]
        ev["downturn" if v["hi"] else "upturn"][i] = (px, {"delay": v["conf"] - v["i"]})
    lastconf = {True: None, False: None}; at = {}
    for i in range(len(cl)):                                     # the last confirmed high / low as of the previous close: the level a break on bar i breaks
        at[i] = dict(lastconf)
        if i in conf:
            lastconf[conf[i]["hi"]] = conf[i]
    for i, px in bfills.items():
        up = braw[i] > 0
        pv = at[i][up]
        ev["breakup" if up else "breakdown"][i] = (px, {"delay": (i - pv["conf"]) if pv is not None else None})
    return {"events": ev, "opens": opens, "closes": cl}


def _value_words(spec, cands, col=None):
    """Any line-like chip's word: its VALUE per bar, from the registry's own machine - the numbers the chart draws. A chip with
    several columns (Bollinger: mid / up / lo) names the one it means."""
    if I.RATIO_SEP in spec:                                       # a ratio chip (2026-09-22): each side read as the chip itself is, then divided - the chart's own rule
        parts = spec.split(I.RATIO_SEP)
        if len(parts) != 2 or col is not None:
            raise ValueError(f"bad ratio {spec!r}")
        sides = []
        for part in parts:
            m_ = I._OPERAND.match(part.strip())
            if not m_:
                raise ValueError(f"bad ratio operand {part!r}")
            sides.append(_value_words(m_.group(1), cands, m_.group(2)))
        return I._ratio_cols(sides[0], sides[1])
    name, ps, unit = I.parse_spec(spec)
    if unit != "b":
        raise ValueError(f"the rule layer reads bar-unit chips for now, not {spec!r}")
    if name in I.SERIES_FN:
        raise ValueError(f"{spec!r} says events, not a value")
    vals = I._run(spec, cands)
    if vals and any(isinstance(v, dict) for v in vals):
        if col is None:
            raise ValueError(f"{spec!r} has several columns: name one")
        return [(v.get(col) if isinstance(v, dict) else None) for v in vals]
    if col is not None:
        raise ValueError(f"{spec!r} has one column, not {col!r}")
    return vals


# ---------------------------------------------------------------- reading a rule ---
def check(rule):
    """Loud on anything the language does not say - a silently ignored condition is a lie."""
    if set(rule) - {"buy", "sell", "exec"} or rule.get("exec", "open") not in ("open", "close"):
        raise ValueError(f"bad rule keys / exec: {sorted(rule)}")
    for part in ("buy", "sell"):
        lines = rule.get(part)
        if not lines:
            raise ValueError(f"a rule needs at least one {part} line")
        for ln in lines:
            if set(ln) - {"on", "if"} or (ln.get("on") is None and not ln.get("if")):
                raise ValueError(f"bad line {ln!r}: an event, conditions, or both")
            on = ln.get("on")
            if on is not None and (set(on) != {"src", "ev"} or on["ev"] not in SWING_EVENTS):
                raise ValueError(f"bad event {on!r}")
            for c in ln.get("if") or []:
                if "fact" in c:
                    ok = c["fact"] in TRADE_FACTS and not (set(c) - {"fact", "not"})
                elif "evfact" in c:
                    ok = on is not None and c["evfact"] in EVENT_FACTS and c.get("op") in OPS and isinstance(c.get("r"), (int, float)) and not (set(c) - {"evfact", "op", "r", "not"})
                else:
                    ok = c.get("op") in OPS and all(_operand_ok(c.get(s)) for s in ("l", "r")) and not (set(c) - {"l", "op", "r", "not"})
                if not ok:
                    raise ValueError(f"bad condition {c!r}")
    return rule


def _operand_ok(o):
    return isinstance(o, dict) and (o == {"price": "close"} or (set(o) == {"num"} and isinstance(o["num"], (int, float))) or ("src" in o and not (set(o) - {"src", "col"})))


# ---------------------------------------------------------------- the interpreter ---
def run(rule, cands):
    """(rule, candles) -> {"fills": [(bar, "in" | "out", price, why)], "pos": [0 | 1 per bar], "rects": the trades}. Walks the bars
    forward once; at most one action per bar. While flat only the buy lines are read, while long only the sell lines."""
    check(rule)
    N = len(cands); cl = [c.get("c") for c in cands]
    swings, values = {}, {}
    def words(src):
        if src not in swings:
            swings[src] = _swing_words(src, cands)
        return swings[src]
    def series(o):
        if "num" in o:
            return None
        if "price" in o:
            return cl
        key = (o["src"], o.get("col"))
        if key not in values:
            values[key] = _value_words(o["src"], cands, o.get("col"))
        return values[key]
    for part in ("buy", "sell"):                                 # everything a rule names is read up front: a bad source fails here, not on bar 900
        for ln in rule[part]:
            if ln.get("on") is not None:
                words(ln["on"]["src"])
            for c in ln.get("if") or []:
                if "l" in c:
                    series(c["l"]); series(c["r"])
    opens = None
    for w in swings.values():
        opens = w["opens"]; break
    if opens is None:
        o_ = [c.get("o") for c in cands]
        opens = o_ if any(v is not None for v in o_) else list(cl)
    exec_close = rule.get("exec", "open") == "close"
    last = {"res": None}                                          # the last CLOSED trade's result: None before the first

    def val(o, t):
        if "num" in o:
            return o["num"]
        s = series(o)
        return s[t] if 0 <= t < N else None

    def holds(c, t, facts):
        """One condition at reading bar t (the previous close, or this close under exec close). Unknown = not satisfied, negated or not."""
        if "fact" in c:                                            # a fact about the strategy's own history is never unknown: before the first trade nothing was lost and nothing paid
            v = last["res"] is not None and ((last["res"] <= 0) if c["fact"] == "lost" else (last["res"] > 0))
        elif "evfact" in c:
            f = (facts or {}).get(c["evfact"])
            if f is None:
                return False
            v = OPS[c["op"]](f, c["r"])
        else:
            a, b = val(c["l"], t), val(c["r"], t)
            if a is None or b is None:
                return False
            v = OPS[c["op"]](a, b)
        return (not v) if c.get("not") else v

    def fire(lines, i, buying):
        """The line that acts on bar i, as (price, why) - or None. Event lines are resting orders: of several, the one the bar
        reaches first (a buy-stop: the lowest fill; a sell-stop: the highest). A line with no event acts only when no event line does."""
        hits = []
        for ln in lines:
            on = ln.get("on")
            if on is None:
                continue
            e = words(on["src"])["events"][on["ev"]].get(i)
            if e is None:
                continue
            if all(holds(c, i - 1, e[1]) for c in ln.get("if") or []):
                hits.append(e[0])
        if hits:
            return (min(hits) if buying else max(hits)), "event"
        for ln in lines:
            if ln.get("on") is not None:
                continue
            t = i if exec_close else i - 1
            if t < 0 or not all(holds(c, t, None) for c in ln["if"]):
                continue
            px = cl[i] if exec_close else opens[i]
            if px is not None:
                return px, "state"
        return None

    pos = [0] * N; fills = []; cur = 0; entry = None; pend = False
    for i in range(N):
        if cl[i] is not None:
            if pend and not cur:                                  # THE LAW (2026-09-30): the buy event's candle was the trigger - the entry is this candle's open (the view's close when it has no open)
                px = opens[i] if opens[i] is not None else cl[i]
                fills.append((i, "in", px, "entry")); cur = 1; entry = px
            pend = False
            hit = fire(rule["sell"] if cur else rule["buy"], i, buying=not cur)
            if hit is not None:
                px, why_ = hit
                if cur:
                    fills.append((i, "out", px, "signal")); last["res"] = (px / entry - 1) if entry else None; cur = 0; entry = None
                elif why_ == "event":
                    pend = True                                    # a buy event: reached this candle, filled at the next open
                else:
                    fills.append((i, "in", px, "entry")); cur = 1; entry = px
        pos[i] = cur
    return {"fills": fills, "pos": pos, "rects": _rd.trade_rects(cl, fills)}


# ---------------------------------------------------------------- serving a rule to the chart ---
def decode(spec):
    """'rule:<base64url JSON>b' -> the rule (checked). The page builds it from the strategy chip's editor."""
    import base64, json
    if not (spec.startswith("rule:") and spec.endswith("b")):
        raise ValueError(f"not a rule spec: {spec[:40]!r}")
    raw = spec[5:-1]
    try:
        rule = json.loads(base64.urlsafe_b64decode(raw + "=" * (-len(raw) % 4)).decode("utf-8"))
    except Exception as e:
        raise ValueError(f"unreadable rule spec ({type(e).__name__})")
    return check(rule)


def encode(rule):
    import base64, json
    return "rule:" + base64.urlsafe_b64encode(json.dumps(rule, separators=(",", ":")).encode("utf-8")).decode("ascii").rstrip("=") + "b"


def serve(rule, cands):
    """A rule over the candles, in a swing chip's shape: pos (the position at each close), marks (one per fill: a buy points
    up, a sell down), rects (the trades with pct / dd / cl - the swing chips' own metric function), meta."""
    r = run(rule, cands)
    cl = [c.get("c") for c in cands]
    marks = [{"t": f[0], "v": f[2], "dir": "up" if f[1] == "in" else "down"} for f in r["fills"]]
    rects = _rd.rects_metrics(cl, r["fills"])
    return {"pos": r["pos"], "marks": marks, "rects": rects, "meta": {"rule": True, "trades": sum(1 for x in rects if x["why"] != "open")}}


# ---------------------------------------------------------------- the rigs ---
def _selftest():
    fails = []
    def chk(name, cond, got=""):
        print(("PASS  " if cond else "FAIL  ") + name + ("" if cond else "  got " + str(got)))
        if not cond:
            fails.append(name)
    R = lambda v: round(v, 4)
    key = lambda x: (x["a"], x["b"], R(x["p0"]), R(x["p1"]), x["why"])
    SW = "swings:10b"                                             # a 10 % zigzag
    up, dn, bu, bd = ({"on": {"src": SW, "ev": e}} for e in SWING_EVENTS)
    turn = {"buy": [up], "sell": [dn]}

    # BY HAND: closes 100, 111 (the low 100 confirmed at 110: in at the OPEN-THROUGH or the level), 121, 108 (the high 121 confirmed at 108.9: out), 119
    h1 = [{"c": v} for v in (100, 111, 121, 108, 119)]
    r = run(turn, h1)
    chk("by hand, closes only: the low 100 confirmed by the 111 close (bar 1) is the trigger - in at the next close 121 (an average has no open); the high 121 confirmed at 108.9 - out at bar 3's close 108 (through the level); the low 108 confirmed by 119 (bar 4) leaves the entry pending",
        [(f[0], f[1], f[2]) for f in r["fills"]] == [(2, "in", 121), (3, "out", 108)] and r["pos"] == [0, 0, 1, 0, 0], r["fills"])
    h2 = [{"o": 100, "h": 100, "l": 100, "c": 100}, {"o": 104, "h": 112, "l": 103, "c": 111}, {"o": 115, "h": 121, "l": 114, "c": 120}, {"o": 105, "h": 106, "l": 104, "c": 105}]
    r = run(turn, h2)
    chk("by hand, real bars: the low 100 is confirmed at 110 on bar 1 (the trigger) -> in at bar 2's open 115; the high 121 confirms at 108.9 - a resting sell - and bar 3 OPENS at 105 through it -> out at the open 105",
        [(f[0], f[1], R(f[2])) for f in r["fills"]] == [(2, "in", 115.0), (3, "out", 105)], r["fills"])

    # THE CHIPS ARE SENTENCES: up-turn / down-turn IS the swing turn chip, break-up / break-down IS the swing break chip - trade for trade
    def zz(lengths, down=1.5, thr=0.10, step=0.01, jag=0.0):
        px = [100.0]
        for u_ in lengths:
            for tgt in (px[-1] * (1 + u_ * thr), None):
                tgt = px[-1] * (1 - down * thr) if tgt is None else tgt
                while abs(px[-1] / tgt - 1) > step:
                    px.append(px[-1] * (1 + step if tgt > px[-1] else 1 - step))
                px.append(tgt)
        out = []
        for i, v in enumerate(px):
            c = v * (1 + jag if i % 5 == 0 else 1 - jag if i % 5 == 2 else 1.0)
            o = px[i - 1] * (1 + (jag if i % 7 == 0 else 0)) if i else c
            out.append({"o": o, "h": max(o, c) * (1 + jag / 2), "l": min(o, c) * (1 - jag / 2), "c": c})
        return out
    tape = zz([1.5, 1.5, 4, 4, 1.5, 4, 2.5, 1.2, 3, 1.3, 3.5, 1.2, 4, 1.5, 1.4, 5, 1.2, 3], jag=0.02)
    for label, rule, chip in (("swing turn", turn, "swturn"), ("swing break", {"buy": [bu], "sell": [bd]}, "swbreak")):
        a = [key(x) for x in run(rule, tape)["rects"]]; b = [key(x) for x in _rd.family(chip, [10], tape)["rects"]]
        chk("the %s chip is a sentence: the rule's trades are the chip's, trade for trade, on a jagged gapping tape (%d trades)" % (label, len(b)), a == b and len(b) >= 5, (len(a), len(b)))
    cts = [{"c": x["c"]} for x in tape]
    a = [key(x) for x in run(turn, cts)["rects"]]; b = [key(x) for x in _rd.family("swturn", [10], cts)["rects"]]
    chk("the same on a closes-only series (a group average): fills at the close", a == b and len(b) >= 5, (len(a), len(b)))
    a = [key(x) for x in run({"buy": [{"on": {"src": "swingscl:10b", "ev": "upturn"}}], "sell": [{"on": {"src": "swingscl:10b", "ev": "downturn"}}]}, tape)["rects"]]
    b = [key(x) for x in _rd.family("swturncl", [10], tape)["rects"]]
    chk("the same in the closes view over real bars (the swings chip's own cl token)", a == b and len(b) >= 5, (len(a), len(b)))

    # OR: two buy lines are alternatives - the position opens on whichever comes first
    both = run({"buy": [up, bu], "sell": [dn]}, tape)
    t_in = [f[0] for f in run(turn, tape)["fills"] if f[1] == "in"]; b_in = [f[0] for f in run({"buy": [bu], "sell": [dn]}, tape)["fills"] if f[1] == "in"]
    o_in = [f[0] for f in both["fills"] if f[1] == "in"]
    chk("OR: with 'up-turn OR break-up' the first entry is the earlier of the two rules' first entries, and every entry is the candle after an up-turn or a break-up",
        o_in[0] == min(t_in[0], b_in[0]) and all((i - 1) in _swing_words(SW, tape)["events"]["upturn"] or (i - 1) in _swing_words(SW, tape)["events"]["breakup"] for i in o_in), (o_in[:4], t_in[:4], b_in[:4]))

    # AND with a VALUE, by hand, and THE TIMING LAW: the value is read at the PREVIOUS close
    sma = {"l": {"price": "close"}, "op": ">", "r": {"src": "sma:3b"}}
    h3 = [{"c": v} for v in (100, 100, 100, 111, 121, 108, 96, 107, 118, 105)]
    r0 = run(turn, h3); r1 = run({"buy": [dict(up, **{"if": [sma]})], "sell": [dn]}, h3)
    chk("AND with a value, by hand: up-turns on bars 3 and 7 (the plain rule enters at bars 4 and 8). At bar 3 the previous close 100 is not above its SMA(3) 100 -> refused; at bar 7 the previous close 96 is below its SMA 108.3 -> refused: no trades",
        [f[0] for f in r0["fills"] if f[1] == "in"] == [4, 8] and r1["fills"] == [], (r0["fills"], r1["fills"]))
    below = dict(sma, op="<")
    r2 = run({"buy": [dict(up, **{"if": [below]})], "sell": [dn]}, h3)
    chk("the mirror: 'previous close BELOW its SMA(3)' takes the bar-7 turn (96 < 108.3; the entry at bar 8) and refuses bar 3 (100 is not below 100)", [f[0] for f in r2["fills"] if f[1] == "in"] == [8], r2["fills"])
    h3b = [dict(c) for c in h3]; h3b[7] = {"c": 140}
    r2b = run({"buy": [dict(up, **{"if": [below]})], "sell": [dn]}, h3b)
    chk("NO LOOK-AHEAD: the event candle's own close does not reach the decision - bar 7 closing at 140 instead of 107 leaves the decision to enter (at bar 8) unchanged",
        [(f[0], f[1]) for f in r2b["fills"]][:1] == [(8, "in")], r2b["fills"])
    r3 = run({"buy": [dict(up, **{"if": [dict(sma, **{"not": True})]})], "sell": [dn]}, h3)
    chk("NOT: 'not (previous close above its SMA)' takes both bars 3 and 7; and a value that is not known yet satisfies nothing, negated or not",
        [f[0] for f in r3["fills"] if f[1] == "in"] == [4, 8] and run({"buy": [dict(up, **{"if": [dict({"l": {"price": "close"}, "op": ">", "r": {"src": "sma:9b"}}, **{"not": True})]})], "sell": [dn]}, h3)["fills"] == [], r3["fills"])

    lost = {"fact": "lost"}
    alb = {"buy": [dict(up, **{"if": [dict(lost, **{"not": True})]}), dict(bu, **{"if": [lost]})], "sell": [dn]}
    seq = zz([1.5, 1.5, 4, 4, 1.5, 4])                            # the plain turn's trades: loss, loss, win, win, loss, win
    ra = run(alb, seq); rp = run(turn, seq)
    res = lambda rr: [x["p1"] > x["p0"] for x in rr["rects"]]
    wv = _swing_words(SW, seq)["events"]
    ia = [f[0] for f in ra["fills"] if f[1] == "in"]; before = [None] + [x["p1"] > x["p0"] for x in ra["rects"]]
    chk("trade facts, 'after a loss, only a break' as two lines (on up-turn if not lost | on break-up if lost): the first entry follows an up-turn (nothing lost yet), every entry after a losing trade follows a break-up, every entry after a paying one an up-turn, and both kinds occur",
        len(ia) >= 3 and (ia[0] - 1) in wv["upturn"] and all(((i - 1) in wv["breakup"]) if won is False else ((i - 1) in wv["upturn"]) for i, won in zip(ia, before)) and any(w is False for w in before[:len(ia)]) and any(w for w in before[1:len(ia)]),
        (ia, before, res(rp)))
    chk("a break-even counts as a loss, and before the first trade nothing was lost and nothing paid: 'lost' and 'paid' are both false then, 'not lost' is true",
        run({"buy": [dict(up, **{"if": [lost]})], "sell": [dn]}, seq)["fills"] == [] and run({"buy": [dict(up, **{"if": [{"fact": "paid"}]})], "sell": [dn]}, seq)["fills"] == [] and len(run({"buy": [dict(up, **{"if": [dict(lost, **{"not": True})]})], "sell": [dn]}, seq)["fills"]) >= 2)

    # a line with NO event: level-triggered, judged on the previous close, filled at this open (or judged and filled at this close)
    st = [{"o": o, "h": max(o, c), "l": min(o, c), "c": c} for o, c in ((100, 100), (100, 100), (100, 100), (101, 106), (107, 109), (108, 99), (98, 97), (97, 104), (105, 108))]
    above = {"l": {"price": "close"}, "op": ">", "r": {"src": "sma:3b"}}
    ro = run({"buy": [{"if": [above]}], "sell": [{"if": [dict(above, op="<")]}]}, st)
    rc = run({"buy": [{"if": [above]}], "sell": [{"if": [dict(above, op="<")]}], "exec": "close"}, st)
    chk("a line with no event, fill at the next open: close 106 > SMA 102 on bar 3 -> in at bar 4's open 107; close 99 < SMA 104.7 on bar 5 -> out at bar 6's open 98; close 104 > SMA 100 on bar 7 -> in at bar 8's open 105",
        [(f[0], f[1], f[2]) for f in ro["fills"]] == [(4, "in", 107), (6, "out", 98), (8, "in", 105)], ro["fills"])
    chk("the same with exec close: judged and filled on the same close - in at 106 (bar 3), out at 99 (bar 5), in at 104 (bar 7)",
        [(f[0], f[1], f[2]) for f in rc["fills"]] == [(3, "in", 106), (5, "out", 99), (7, "in", 104)], rc["fills"])

    # the event's own fact
    d_ = _swing_words(SW, tape)["events"]["upturn"]; dl = sorted({e[1]["delay"] for e in d_.values()})
    cut = dl[len(dl) // 2]
    rd = run({"buy": [dict(up, **{"if": [{"evfact": "delay", "op": "<=", "r": cut}]})], "sell": [dn]}, tape)
    chk("an event's own fact: 'up-turn with delay <= %d bars' enters only on such turns, and there are turns it refuses (delays on this tape: %s)" % (cut, dl),
        all(d_[f[0] - 1][1]["delay"] <= cut for f in rd["fills"] if f[1] == "in") and len(dl) > 1 and len(rd["fills"]) > 0, rd["fills"][:4])

    # CAUSALITY: what happened up to bar t does not depend on the tape after t
    full = run({"buy": [dict(up, **{"if": [below]}), bu], "sell": [dn, {"if": [dict(above, op="<")]}]}, tape); T = len(tape) * 2 // 3
    part = run({"buy": [dict(up, **{"if": [below]}), bu], "sell": [dn, {"if": [dict(above, op="<")]}]}, tape[:T + 1])
    chk("causal: the fills up to bar t are the same whether the tape ends at t or runs on", [f for f in full["fills"] if f[0] <= T] == part["fills"] and len(part["fills"]) >= 4, (len(full["fills"]), len(part["fills"])))

    # A RATIO AS A VALUE (2026-09-22): the measured condition itself - the 21-bar range over the lifetime wiggle, read at the previous close
    rr_ = _value_words("rangepct:21b~/~wiggle:b", tape); a_ = _value_words("rangepct:21b", tape); w_ = _value_words("wiggle:b", tape)
    hot = {"l": {"src": "rangepct:21b~/~wiggle:b"}, "op": ">=", "r": {"num": 1.0}}
    rq = run({"buy": [dict(up, **{"if": [hot]})], "sell": [dn]}, tape)
    chk("a ratio chip is a value like any other: rangepct 21 / wiggle equals the two chips divided bar by bar, and 'on up-turn if the ratio >= 1' enters only where the ratio AT THE PREVIOUS CLOSE was >= 1",
        all((r is None) == (a is None or w is None) and (r is None or abs(r - a / w) < 1e-12) for r, a, w in zip(rr_, a_, w_)) and len(rq["fills"]) >= 2 and all(rr_[f[0] - 2] is not None and rr_[f[0] - 2] >= 1.0 for f in rq["fills"] if f[1] == "in"),
        [(f[0], rr_[f[0] - 2]) for f in rq["fills"] if f[1] == "in"][:4])

    # SERVED TO THE CHART: the spec round-trips, and the served trades carry the swing chips' own numbers
    sp_ = encode(turn)
    sv = serve(decode(sp_), tape); fam = _rd.family("swturn", [10], tape)
    chk("a rule served to the chart: the spec round-trips through base64url, the served trades equal the swing turn chip's WITH their result / drawdown / worst cost, one mark per fill, the position column is the chip's",
        decode(sp_) == turn and [(x["a"], x["b"], R(x["pct"]), R(x["dd"]), R(x["cl"])) for x in sv["rects"]] == [(x["a"], x["b"], R(x["pct"]), R(x["dd"]), R(x["cl"])) for x in fam["rects"]]
        and len(sv["marks"]) == len(run(turn, tape)["fills"]) and sv["pos"] == fam["cols"]["sig"], (len(sv["rects"]), len(fam["rects"])))
    bad_spec = 0
    for sp2 in ("rule:!!!b", "rule:" + sp_[5:-1] + "d", encode({"buy": [up]})[:-1] + "b"):
        try:
            decode(sp2)
        except ValueError:
            bad_spec += 1
    chk("an unreadable spec, one without its unit letter, and a rule with no sell side are each refused", bad_spec == 3, bad_spec)

    # the language is loud
    bad = 0
    for rr in ({"buy": [up]}, {"buy": [{"on": {"src": SW, "ev": "sideways"}}], "sell": [dn]}, {"buy": [{"if": []}], "sell": [dn]}, {"buy": [dict(up, **{"if": [{"l": {"price": "close"}, "op": "~", "r": {"num": 1}}]})], "sell": [dn]},
               {"buy": [{"if": [{"evfact": "delay", "op": "<=", "r": 2}]}], "sell": [dn]}, {"buy": [up], "sell": [dn], "exec": "noon"}, {"buy": [{"on": {"src": "swturn:10b", "ev": "upturn"}}], "sell": [dn]}):
        try:
            run(rr, h3)
        except ValueError:
            bad += 1
    chk("loud: a missing sell rule, an unknown event, an empty line, an unknown comparator, an event fact on a line with no event, an unknown fill, a source that is not a swings chip - each is an error", bad == 7, bad)
    print("RESULT: " + ("ALL PASS" if not fails else "%d FAILURES: %s" % (len(fails), fails)))
    return not fails


if __name__ == "__main__":
    if "--selftest" in sys.argv:
        sys.exit(0 if _selftest() else 1)
