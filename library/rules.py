"""THE RULE LAYER (indicator first): a strategy is BUY lines and SELL lines written in
what the indicators on the chart can say.

THE LANGUAGE. A rule is lines; the lines are alternatives (OR). A line is at most one WHEN (an event: the moment to act) and any number of
WHILE conditions, all of which must hold (AND); any condition can be negated (NOT). A line of conditions alone means "be in whenever
they hold".

  rule   = {"buy": [line, ...], "sell": [line, ...]}
  line   = {"when": clause, "while": [cond, ...]}                    either part may be left out, not both
  clause = {"src": <a line's spec>, "offset": k?, "last": n?, "what": <a word of its family>, "obj": object}
  object = {"num": x} | {"src": <another line's spec>, "offset": k?, "last": n?} | {"pct": p, "src": ..., "offset": k?, "last": n?}
                                                                     obj only where the word takes one: a number, a line comparable
                                                                     with it (comparable), or a percentage and such a line
  cond   = clause + {"not": bool}
         | {"fact": "lost" | "paid", "not": bool}                    the strategy's own last closed trade
         | {"fact": "delay", "op": "<=" | ">=", "r": n, "not": bool} the swing event's delay in candles (a line whose when is a swing event)
         | {"fact": "held", "op": "<=" | ">=", "r": n, "res": size?, "not": bool} the position held: the closes of candles of `res` (the
                                                                     chart's when none) since the buy filled - a sell line's (2026-10-15)

EVERY LINE AT ANY OF ITS CANDLES. A line in a row - the subject or the object - is read at its OFFSET: 0 (said by
saying nothing) the candle the row is read at, -1 the one of ITS OWN candles before it, and so on (never ahead: the door has no future).
LAST n reads n of its candles, the one at its offset and the n - 1 before it, and the word holds when it holds for every one of them
against every one of the other side's: "the close is above the high, 1 back, the last 5" = above each of the 5 highs before this candle,
the highest of them. The same line on both sides at another offset is a line against itself: SMA 200 above SMA 200 1 back.

THE VOCABULARY - each indicator family's own words (WORDS), the one list the editor offers and the engine runs (rule_strategy):
  swings      when: turns up, turns down, breaks up, breaks down - the swing structure's events, at their price levels (they can rest);
              while: in an up-swing (from the close that confirms an up-turn to the close that confirms the next down-turn), in a
              down-swing (the reverse) - none before the first turn is confirmed. Its events and state are the structure's, read at
              the candle the row is read at: no offset, no last.
  macd        when: the line crosses above / below the signal, above / below zero; while: the line above / below the signal, above /
              below zero - each of its candles' line against that candle's signal
  a line      every other: THE CANDLE'S OWN PARTS (2026-10-16: open, high, low, close, volume, dollar volume - on the chart's security or
              another's, at the chart's candles or a set size, nothing to add first), an average (sma, ema, kama, vwema, wma, hull - of
              the close, or of the line it is of: sma:20(dollars)), a level (rsi, connors rsi, ibs, adx, chop, cmf, atr, range %, $
              volume, beta, wiggle), a ratio of two indicators, a line's change per candle (~d).
              when: crosses above / below a number or another line it is comparable with; while: is above / below a number or such a
              line, is greater / less by a percentage than such a line (2026-10-16: volume greater by 15% than volume 1 back).
  A LINE AGAINST ANOTHER LINE (2026-10-09): two
  lines are COMPARABLE when they measure the same thing (measures) - the price (the candle's open, high, low, close and an average of
  them) of the same security (the chart's own, or the same ticker's on another source: SPY's lines with SPY's, never with AAPL's price),
  its volume with its volume, dollar volume with dollar volume, a level with its own kind (RSI 14 with RSI 28 - a level in its
  security's price, the ATR, only on the same security), a change with the change of the same thing; a line with itself (at another
  offset). Each read at its own candles as known at the rule's close (EMA 50 daily against EMA 20 weekly: the week as of its last
  completed one), the rule checking at the finest of them. Not words (2026-10-05): rising / falling - a line above itself 1
  back says it.
WHAT THE WORDS MEAN, at a candle's close t, from values known at that close (the candle before t is t-1): above = every value of the
subject above every value of the object at t; crosses above = above at t and not at t-1; greater by p% than b = above b + p% of |b|
(less by: below b - p% of |b|). A value not known yet satisfies nothing, negated or not. Only the swing events have a price level before
the candle trades, so only they can rest as orders.

THE RUNNING IS THE ENGINE'S (library/rule_strategy.py); the execution is stated beside the rule (the spec's ~x suffix,
library/engine_chart.split_rule). This module is the language alone: its words, its check (loud on anything it does not say) and its spec.
A rule written before the vocabulary (lines of "on" / "if") is refused: remove the strategy and add it again (the no-scaffolding rule).

Run the rigs: python library/rules.py --selftest
"""
import sys


OPS = {">": lambda a, b: a > b, "<": lambda a, b: a < b, ">=": lambda a, b: a >= b, "<=": lambda a, b: a <= b}
TRADE_FACTS = ("lost", "paid")
SWING_EVENTS = ("upturn", "downturn", "breakup", "breakdown")

# each family's words: what -> (the words shown, the object it takes: None | "number" | "line" | "number|line" | "pct"); a when-word is a
# moment ("crosses above": true on one candle), a while-word a state ("is above": true as long as it holds) - the editor shows the two groups
WORDS = {
    "swings": {"when": {"upturn": ("turns up", None), "downturn": ("turns down", None), "breakup": ("breaks up", None), "breakdown": ("breaks down", None)},
               "while": {"up_swing": ("is in an up-swing", None), "down_swing": ("is in a down-swing", None)}},
    "macd": {"when": {"cross_up_signal": ("line crosses above the signal", None), "cross_down_signal": ("line crosses below the signal", None),
                      "cross_up_zero": ("line crosses above zero", None), "cross_down_zero": ("line crosses below zero", None)},
             "while": {"above_signal": ("line is above the signal", None), "below_signal": ("line is below the signal", None),
                       "above_zero": ("line is above zero", None), "below_zero": ("line is below zero", None)}},
    "line": {"when": {"cross_up": ("crosses above", "number|line"), "cross_down": ("crosses below", "number|line")},
             "while": {"above": ("is above", "number|line"), "below": ("is below", "number|line"),
                       "above_by": ("is greater by", "pct"), "below_by": ("is less by", "pct")}},
}
OBJECTS = {"number": "a number", "line": "a line it is comparable with", "pct": "a percentage and a line it is comparable with"}   # what a word's object may be
CANDLE_PARTS = {"open": ("price", True), "high": ("price", True), "low": ("price", True), "close": ("price", True),
                "volume": ("volume", True), "dollars": ("dollars", False)}   # THE CANDLE'S OWN PARTS: what each measures, and whether that is its security's own (shares, a price) or any security's (dollars)
PRICE_LINES = ("sma", "ema", "kama", "vwema", "wma", "hull")
LEVELS = ("rsi", "crsi", "ibs", "adx", "chop", "cmf", "atr", "rangepct", "dvol", "beta", "wiggle")
PRICED_LEVELS = ("atr",)                             # a level measured in its security's price: compared only on the same security
RATIO_SEP = "~/~"                                    # indicators.RATIO_SEP: a ratio of two indicators is a line


def family(spec):
    """The family whose words a line speaks, read off its spec's name (indicators.spec_name: a spec may have no parameters - wiggle)
    - None for one that speaks none."""
    import indicators as _ind
    if not isinstance(spec, str):
        return None
    if RATIO_SEP in spec:
        return "line"
    name = _ind.spec_name(spec) or ""
    if name.startswith("swings"):
        return "swings"
    if name == "macd":
        return "macd"
    if name in CANDLE_PARTS or name in PRICE_LINES or name in LEVELS:
        return "line"
    return None


def measures(spec, chart=None):
    """WHAT A LINE MEASURES (2026-10-09): two lines are comparable when they measure the same thing. ("price", security) - a price: the
    candle's open, high, low, close or an average of them, its source's (~s) security or the chart's; ("volume", security) its shares;
    ("dollars",) dollar volume, any security's; (name, security) - a level in its security's price (PRICED_LEVELS); (name,) - a level that is
    its own kind of number (RSI is RSI on any security); an average measures its source; a change per candle (~d) the change of what its
    line measures; None - a line nothing else compares with (a ratio: its units are its operands'; swings, MACD). `chart` = the chart's
    security; None when not known (a line with no source then measures the chart's, whichever that is)."""
    import indicators as _ind
    if family(spec) != "line" or RATIO_SEP in spec:
        return None
    base, tk, _res = _ind.split_source(spec)
    core, k = _ind.split_deriv(base)
    m = _measures_of(core, tk or chart)
    return m if (m is None or not k) else ("change of " * k + m[0],) + m[1:]


def _measures_of(core, sec):
    import indicators as _ind
    name = _ind.spec_name(core)
    inner = _ind.split_of(core)[1]
    if name in CANDLE_PARTS and inner is None:
        what, own = CANDLE_PARTS[name]
        return (what, sec) if own else (what,)
    if name in PRICE_LINES:                                     # an average measures what its source measures (2026-10-15): the price, or the line it is of
        if inner is None:
            return ("price", sec)
        m_ = _ind._OPERAND.match(inner.strip())
        return None if m_.group(2) else measures(m_.group(1), sec)
    if name in LEVELS:
        return (name, sec) if name in PRICED_LEVELS else (name,)
    return None


def comparable(a, b, chart=None):
    """May a rule compare line `a` with line `b` (crosses above, above ...)? A line with itself (read at another offset - check refuses one
    at the same), or two lines that measure the same thing (measures). With the chart not known, a line with no source may be any
    security's: only the chart's engine (rule_strategy.facts with the chart) can refuse it."""
    if a == b:
        return family(a) == "line"
    ma, mb = measures(a, chart), measures(b, chart)
    if ma is None or mb is None or ma[0] != mb[0]:
        return False
    return len(ma) == 1 or ma[1] is None or mb[1] is None or ma[1] == mb[1]


def vocabulary(spec):
    """What the editor offers for an indicator: {"family", "when": [[what, words, obj]], "while": [...]} - or None when it speaks none."""
    f = family(spec)
    if f is None:
        return None
    return {"family": f, "when": [[w, t, o] for w, (t, o) in WORDS[f]["when"].items()], "while": [[w, t, o] for w, (t, o) in WORDS[f]["while"].items()]}


def _whole(x):
    return isinstance(x, int) and not isinstance(x, bool)


def _span_bad(d, who):
    """A line's offset and last as written: an offset 0 or before (the door has no future), a last of one candle or more."""
    off, last = d.get("offset", 0), d.get("last", 1)
    if not _whole(off) or off > 0:
        return "%s: an offset is 0 (the candle the row is read at) or a number of its candles before it (-1, -2 ...): %r" % (who, off)
    if not _whole(last) or last < 1:
        return "%s: last is a number of candles, 1 or more: %r" % (who, last)
    return None


def _clause_ok(c, part, negatable, chart=None):
    allowed = {"src", "what", "obj", "offset", "last"} | ({"not"} if negatable else set())
    if not isinstance(c, dict) or set(c) - allowed or "src" not in c or "what" not in c:
        return "a %s is a line, one of its words and its object: %r" % (part, c)
    f = family(c["src"])
    if f is None:
        return "%r speaks no words a rule can use" % c["src"]
    w = WORDS[f][part].get(c["what"])
    if w is None:
        return "%r is not a %s of %s (%s)" % (c["what"], part, c["src"], ", ".join(WORDS[f][part]) or "it has none")
    if f == "swings" and ("offset" in c or "last" in c):
        return "%s speaks of its structure's events and state at the candle the row is read at: no offset, no last" % c["src"]
    bad = _span_bad(c, c["src"])
    if bad:
        return bad
    kinds = w[1].split("|") if w[1] else []
    obj = c.get("obj")
    if not kinds:
        return None if obj is None else "%r takes no object: %r" % (c["what"], c)
    if not isinstance(obj, dict):
        return "%r takes %s: %r" % (c["what"], " or ".join(OBJECTS[k] for k in kinds), c)
    num = "number" in kinds and set(obj) == {"num"} and isinstance(obj["num"], (int, float)) and not isinstance(obj["num"], bool)
    keys = {"src", "offset", "last"} | ({"pct"} if "pct" in kinds else set())
    line = ("line" in kinds or "pct" in kinds) and isinstance(obj.get("src"), str) and not (set(obj) - keys) and (("pct" in obj) == ("pct" in kinds))
    if not (num or line):
        return "%r takes %s: %r" % (c["what"], " or ".join(OBJECTS[k] for k in kinds), c)
    if line:
        bad = _span_bad(obj, obj["src"])
        if bad:
            return bad
        if "pct" in obj and not (isinstance(obj["pct"], (int, float)) and not isinstance(obj["pct"], bool) and obj["pct"] > 0):
            return "greater / less by a percentage above 0: %r" % (obj["pct"],)
        if not comparable(c["src"], obj["src"], chart):
            return "%s and %s do not measure the same thing - a line is compared only with a line it is comparable with (the same security's price; its volume; a level of its own kind)" % (c["src"], obj["src"])
        if obj["src"] == c["src"] and obj.get("offset", 0) == c.get("offset", 0) and obj.get("last", 1) == c.get("last", 1):
            return "%s against itself at the same candles says nothing - read one side at another offset" % c["src"]
    return None


def _size_ok(res):
    """A row's candles: none (the chart's) or a candle size the calendar knows."""
    if res is None:
        return True
    import exchange_time as XT
    try:
        XT.size_of(str(res))
        return True
    except ValueError:
        return False


def check(rule, chart=None):
    """Loud on anything the language does not say - a silently ignored condition is a lie. `chart` = the chart's security, when known
    (two lines compared: comparable)."""
    if not isinstance(rule, dict) or set(rule) - {"buy", "sell"}:
        raise ValueError("a rule is its buy and sell lines - its execution is stated beside it (entry and exits): %r" % (sorted(rule) if isinstance(rule, dict) else rule))
    for part in ("buy", "sell"):
        lines = rule.get(part)
        if not lines:
            raise ValueError("a rule needs at least one %s line" % part)
        for ln in lines:
            if isinstance(ln, dict) and ("on" in ln or "if" in ln):
                raise ValueError("this strategy was written before the rules' vocabulary (2026-10-05) - remove it and add it again")
            if not isinstance(ln, dict) or set(ln) - {"when", "while"} or (ln.get("when") is None and not ln.get("while")):
                raise ValueError("bad line %r: a when, conditions, or both" % (ln,))
            wh = ln.get("when")
            if wh is not None:
                bad = _clause_ok(wh, "when", False, chart)
                if bad:
                    raise ValueError(bad)
            swing_when = wh is not None and family(wh["src"]) == "swings"
            for c in ln.get("while") or []:
                if isinstance(c, dict) and "fact" in c:
                    if c["fact"] in TRADE_FACTS:
                        ok = not (set(c) - {"fact", "not"})
                    elif c["fact"] == "delay":
                        ok = swing_when and c.get("op") in ("<=", ">=") and isinstance(c.get("r"), (int, float)) and not (set(c) - {"fact", "op", "r", "not"})
                    elif c["fact"] == "held":               # THE POSITION HELD (2026-10-15): a sell line's - a buy is decided while nothing is held
                        ok = part == "sell" and c.get("op") in ("<=", ">=") and isinstance(c.get("r"), (int, float)) and not isinstance(c.get("r"), bool) and _size_ok(c.get("res")) and not (set(c) - {"fact", "op", "r", "res", "not"})
                    else:
                        ok = False
                    if not ok:
                        raise ValueError("bad fact %r (the last trade lost / paid; the delay only on a line whose when is a swing event; the position held only on a sell line, at least / at most a number of candles)" % (c,))
                else:
                    bad = _clause_ok(c, "while", True, chart)
                    if bad:
                        raise ValueError(bad)
    return rule


# ---------------------------------------------------------------- the spec ---
def decode(spec):
    """'rule:<base64url JSON>' -> the rule (checked). The page builds it from the strategy's editor."""
    import base64, json
    if not spec.startswith("rule:"):
        raise ValueError(f"not a rule spec: {spec[:40]!r}")
    raw = spec[5:]
    try:
        rule = json.loads(base64.urlsafe_b64decode(raw + "=" * (-len(raw) % 4)).decode("utf-8"))
    except Exception as e:
        raise ValueError(f"unreadable rule spec ({type(e).__name__})")
    return check(rule)


def encode(rule):
    import base64, json
    return "rule:" + base64.urlsafe_b64encode(json.dumps(rule, separators=(",", ":")).encode("utf-8")).decode("ascii").rstrip("=")


# ---------------------------------------------------------------- the rigs ---
def _selftest():
    fails = []

    def chk(name, cond, got=""):
        print(("PASS  " if cond else "FAIL  ") + name + ("" if cond else "  got " + str(got)))
        if not cond:
            fails.append(name)
    SW = "swings:10"
    up, dn = ({"when": {"src": SW, "what": e}} for e in ("upturn", "downturn"))
    turn = {"buy": [up], "sell": [dn]}
    sp_ = encode(turn)
    chk("the spec round-trips through base64url", decode(sp_) == turn, sp_)
    chk("each indicator's family read off its spec: swings, macd, a line (an average, a level, a ratio, the candle's parts, a change); one that speaks none; a spec with no parameters (wiggle) and one on another source",
        [family(s) for s in ("swingscl:10", "macd:12,26,9", "sma:200", "rsi:14", "rangepct:21~/~wiggle", "boll:20,2", "wiggle", "wiggle~sSPY@2018-01-02/1W", "sma:20~sSPY@2018-01-02/1W", "high", "volume~sQQQ/1D", "sma:50~s/1D~d")]
        == ["swings", "macd", "line", "line", "line", None, "line", "line", "line", "line", "line", "line"])
    v = vocabulary("macd:12,26,9")
    chk("the vocabulary of MACD: its whens and whiles with their words; an indicator with none gets none",
        v["family"] == "macd" and ["cross_up_signal", "line crosses above the signal", None] in v["when"] and ["above_signal", "line is above the signal", None] in v["while"] and vocabulary("boll:20,2") is None, v)
    chk("no family says rising / falling, and no word says the price (2026-10-16: the candle's close is a line of its own); every line speaks one list - crosses, above / below a number or a line, greater / less by a percentage than a line; swings have their two states",
        not any(w in ("rising", "falling", "hist_rising", "hist_falling") or w.startswith("price_") for f_ in WORDS.values() for part_ in f_.values() for w in part_)
        and vocabulary("sma:200") == vocabulary("rsi:14") == vocabulary("high")
        and vocabulary("sma:200")["while"] == [["above", "is above", "number|line"], ["below", "is below", "number|line"], ["above_by", "is greater by", "pct"], ["below_by", "is less by", "pct"]]
        and vocabulary("rsi:14")["when"] == [["cross_up", "crosses above", "number|line"], ["cross_down", "crosses below", "number|line"]]
        and [w[0] for w in vocabulary(SW)["while"]] == ["up_swing", "down_swing"])
    A, S1, S2 = "AAPL@2018-01-02", "~sSPY@2018-01-02/1W", "~sSPY@2018-01-02"
    pairs = [("ema:50", "sma:200", A, True), ("ema:50", "ema:20~s/1W", A, True), ("ema:50", "ema:20" + S1, A, False), ("ema:50", "ema:20" + S1, "SPY@2018-01-02", True),
             ("ema:50" + S2, "sma:200" + S1, A, True), ("rsi:14", "rsi:28", A, True), ("rsi:14", "rsi:14" + S1, A, True), ("rsi:14", "adx:14", A, False),
             ("atr:14", "atr:28", A, True), ("atr:14", "atr:14" + S1, A, False), ("ema:50", "rsi:14", A, False), ("ema:50", "ema:50", A, True),
             ("rangepct:21~/~wiggle", "rangepct:63~/~wiggle", A, False), ("rangepct:21~/~wiggle", "rangepct:21~/~wiggle", A, True), ("macd:12,26,9", "macd:5,35,5", A, False),
             ("macd:12,26,9", "macd:12,26,9", A, False), ("ema:50", "ema:20" + S1, None, True),
             ("close", "high", A, True), ("close", "sma:200", A, True), ("high~s/1D", "close~s/1W", A, True), ("close" + S2, "sma:200" + S2, A, True), ("close", "sma:200" + S2, A, False),
             ("volume", "volume~s/1D", A, True), ("volume", "sma:20(volume)", A, True), ("volume", "close", A, False), ("dollars", "sma:20(dollars)", A, True), ("dollars", "volume", A, False),
             ("atr:14", "sma:20(atr:14)", A, True), ("atr:14", "close", A, False), ("sma:50~d", "sma:200", A, False), ("sma:50~d", "sma:200~d", A, True), ("close~d", "sma:50~d", A, True)]
    got = [comparable(a, b, ch) for a, b, ch, _ in pairs]
    chk("comparable: the price of one security - its candle's open, high, low, close and its averages, at any candle size (SPY's with SPY's, and on SPY's own chart a line with no source is SPY's); its volume with its volume; dollar volume with dollar volume; a level with its own kind on any security (RSI 14 with SPY's weekly RSI), the ATR only on its own security (and with its own average); a change with the change of the same thing; a line with itself (read at another offset) - a ratio too; never a price with a level or a volume, a change with a price, two MACDs; with the chart not known a line with no source may be any security's",
        got == [x[3] for x in pairs], [(a, b, g) for (a, b, _c, w), g in zip(pairs, got) if g != w])
    two = {"buy": [{"when": {"src": "ema:50", "what": "cross_up", "obj": {"src": "sma:200"}}, "while": [{"src": "rsi:14", "what": "above", "obj": {"src": "rsi:28"}}]}],
           "sell": [{"when": {"src": "ema:50", "what": "cross_down", "obj": {"src": "sma:200"}}}]}
    chk("a rule comparing lines is accepted: EMA 50 crossing above SMA 200 while RSI 14 is above RSI 28", check(two, A) is two)
    loud2 = []
    for rr, ch in (({"buy": [{"when": {"src": "ema:50", "what": "cross_up", "obj": {"src": "rsi:14"}}}], "sell": [dn]}, A),
                   ({"buy": [{"when": {"src": "ema:50", "what": "cross_up", "obj": {"src": "ema:20" + S1}}}], "sell": [dn]}, A),
                   ({"buy": [{"when": {"src": "ema:50", "what": "cross_up"}}], "sell": [dn]}, A),
                   ({"buy": [{"when": {"src": "rsi:14", "what": "cross_up", "obj": {"src": "rsi:28", "num": 3}}}], "sell": [dn]}, A)):
        try:
            check(rr, ch)
        except ValueError as e:
            loud2.append(str(e))
    chk("loud: a price line against a level; against another security's price; a cross given nothing; an object with both a line and a number - each an error naming why",
        len(loud2) == 4 and "do not measure the same thing" in loud2[0] and "do not measure the same thing" in loud2[1], loud2)
    # THE CHART'S OWN LINES AND AN AVERAGE OF A LINE (2026-10-15)
    ms = [measures(x, A) for x in ("close", "volume", "dollars", "sma:20(volume)", "sma:20(dollars)", "sma:20(atr:14)", "ema:9(sma:20(volume))", "sma:9(macd:12,26,9:hist)", "rsi:14(volume)", "low~sQQQ/1D", "high~d")]
    chk("what each line measures - the candle's parts (a price, shares, dollars on any security), an average its source (volume on its security, dollars on any, ATR on its security, nested through), a MACD line nothing, an RSI is RSI, another ticker's low its price, a change of the high the change of the price",
        ms == [("price", A), ("volume", A), ("dollars",), ("volume", A), ("dollars",), ("atr", A), ("volume", A), None, ("rsi",), ("price", "QQQ"), ("change of price", A)], ms)
    base_ok, base_bad = [], []
    for rr in ({"buy": [{"when": {"src": "dollars", "what": "cross_up", "obj": {"num": 50}}, "while": [{"src": "sma:20(dollars)", "what": "above", "obj": {"num": 50}}]}], "sell": [dn]},
               {"buy": [{"when": {"src": "volume", "what": "cross_up", "obj": {"src": "sma:20(volume)"}}, "while": [{"src": "sma:20(dollars)", "what": "above", "obj": {"src": "sma:50(dollars)"}}]}], "sell": [dn]},
               {"buy": [{"when": {"src": "close", "what": "cross_up", "obj": {"src": "sma:20"}}}], "sell": [{"when": {"src": "sma:20", "what": "cross_up", "obj": {"src": "close"}}}]}):
        try:
            base_ok.append(check(rr, A) is rr)
        except ValueError as e:
            base_ok.append(str(e))
    for rr in ({"buy": [{"when": {"src": "sma:20(volume)", "what": "cross_up", "obj": {"src": "sma:20"}}}], "sell": [dn]},
               {"buy": [{"when": {"src": "volume", "what": "cross_up", "obj": {"src": "close"}}}], "sell": [dn]}):
        try:
            check(rr, A)
        except ValueError as e:
            base_bad.append(str(e))
    chk("rules on the candle's lines: dollar volume crossing above $50M while its SMA 20 is above $50M (a floor); the volume crossing above its SMA 20 while SMA 20 of "
        "dollar volume is above SMA 50 of dollar volume; the close crossing above SMA 20 and SMA 20 crossing above the close - accepted. Refused by name: an average of "
        "volume against an average of price, the volume against the close",
        base_ok == [True, True, True] and len(base_bad) == 2 and all("do not measure the same thing" in b for b in base_bad), (base_ok, base_bad))
    art = {"buy": [{"while": [{"src": "close~s/1D", "what": "above", "obj": {"src": "sma:200~s/1D"}},
                              {"src": "sma:200~s/1D", "what": "above", "obj": {"src": "sma:200~s/1D", "offset": -1}},
                              {"src": "atr:14~s/1D", "offset": -1, "what": "below", "obj": {"src": "sma:20(atr:14)~s/1D"}},
                              {"src": "close~s/1D", "what": "above", "obj": {"src": "high~s/1D", "offset": -1, "last": 5}},
                              {"src": "volume~s/1D", "what": "above_by", "obj": {"pct": 15, "src": "volume~s/1D", "offset": -1}},
                              {"src": "sma:30(volume)~s/1D", "what": "above", "obj": {"num": 0.5}}]}],
           "sell": [{"when": {"src": "close~s/1D", "last": 3, "what": "cross_down", "obj": {"src": "sma:10~s/1D"}}}]}
    chk("THE ATR BREAKOUT'S ENTRY AS WRITTEN is accepted: the close above SMA 200, SMA 200 above itself 1 back, ATR 1 back below SMA 20 of ATR, the close above "
        "the high 1 back over the last 5, the volume greater by 15% than the volume 1 back, SMA 30 of volume above 0.5 (M shares); a sell when the last 3 closes cross below SMA 10",
        check(art, A) is art)
    off_bad = []
    for c_ in ({"src": "close", "offset": 1, "what": "above", "obj": {"num": 1}},
               {"src": "close", "what": "above", "obj": {"src": "high", "offset": 2}},
               {"src": "close", "last": 0, "what": "above", "obj": {"num": 1}},
               {"src": "close", "offset": -1.5, "what": "above", "obj": {"num": 1}},
               {"src": "close", "what": "above_by", "obj": {"num": 15}},
               {"src": "close", "what": "above_by", "obj": {"src": "high"}},
               {"src": "close", "what": "above", "obj": {"pct": 15, "src": "high"}},
               {"src": "volume", "what": "above_by", "obj": {"pct": 0, "src": "volume", "offset": -1}},
               {"src": "volume", "what": "above_by", "obj": {"pct": 15, "src": "close"}},
               {"src": "sma:200", "what": "above", "obj": {"src": "sma:200"}},
               {"src": SW, "offset": -1, "what": "up_swing"},
               {"src": "close", "what": "above", "obj": {"num": 1, "offset": -1}}):
        try:
            check({"buy": [{"while": [c_]}], "sell": [dn]}, A)
        except ValueError as e:
            off_bad.append(str(e))
    chk("refused by name: an offset ahead (the subject's, the object's) or not a whole number; last 0; greater by given a number, or a line without its percentage; a "
        "percentage on a word that takes none; greater by 0%; greater by than a line of another kind; a line against itself at the same candles; an offset on swings; "
        "an offset on a number", len(off_bad) == 12 and "an offset is 0" in off_bad[0] and "an offset is 0" in off_bad[1]
        and "says nothing" in off_bad[9] and "no offset, no last" in off_bad[10], off_bad)
    good = {"buy": [{"when": {"src": "macd:12,26,9", "what": "cross_up_signal"}, "while": [{"src": "close", "what": "above", "obj": {"src": "sma:200"}}, {"src": "rsi:14", "what": "below", "obj": {"num": 70}, "not": True}]},
                    {"while": [{"src": SW, "what": "up_swing"}, {"src": "close", "what": "above", "obj": {"src": "ema:20"}}]}],
            "sell": [{"when": {"src": "rsi:14", "what": "cross_down", "obj": {"num": 50}}}, dict(dn, **{"while": [{"fact": "delay", "op": "<=", "r": 3}, {"fact": "lost", "not": True}]})]}
    chk("a rule in every word kind is accepted: a MACD cross with the close above an average and a negated level as conditions, a line of conditions alone (in an up-swing, the close above an EMA), a level's cross, a swing event with its delay and a trade fact",
        check(good) is good)
    bad = []
    for rr in ({"buy": [up]},
               {"buy": [{"when": {"src": SW, "what": "sideways"}}], "sell": [dn]},
               {"buy": [{"while": []}], "sell": [dn]},
               {"buy": [{"when": {"src": "rsi:14", "what": "cross_up"}}], "sell": [dn]},
               {"buy": [{"when": {"src": "sma:20", "what": "cross_up", "obj": {"src": "rsi:14"}}}], "sell": [dn]},
               {"buy": [{"when": {"src": "macd:12,26,9", "what": "cross_up_signal", "obj": {"num": 1}}}], "sell": [dn]},
               {"buy": [{"when": {"src": "boll:20,2", "what": "rising"}}], "sell": [dn]},
               {"buy": [{"when": {"src": SW, "what": "up_swing"}}], "sell": [dn]},
               {"buy": [{"when": {"src": "rsi:14", "what": "cross_up", "obj": {"num": 30}}, "while": [{"fact": "delay", "op": "<=", "r": 2}]}], "sell": [dn]},
               {"buy": [{"on": {"src": SW, "ev": "upturn"}}], "sell": [{"on": {"src": SW, "ev": "downturn"}}]},
               {"buy": [up], "sell": [dn], "exec": "open"},
               {"buy": [{"while": [{"src": "rsi:14", "what": "rising"}]}], "sell": [dn]},
               {"buy": [{"while": [{"src": "sma:200", "what": "price_above"}]}], "sell": [dn]}):
        try:
            check(rr)
        except ValueError as e:
            bad.append(str(e))
    chk("loud: no sell side; a word the swings do not say; an empty line; a level's cross with no number; a price line crossing a line it is not comparable with; MACD's cross given an object; an indicator with no words; a while used as a when (in an up-swing); a delay on a line whose when is not a swing event; a rule written before the vocabulary; an execution inside the rule; rising (not a word); the price words (deleted 2026-10-16) - each an error",
        len(bad) == 13 and "before the rules' vocabulary" in bad[9] and "is not a while of" in bad[12], bad)
    held_ok = {"buy": [{"when": {"src": "rsi:2~s/1D", "what": "cross_down", "obj": {"num": 5}}}],
               "sell": [{"while": [{"fact": "held", "op": ">=", "r": 10, "res": "1D"}]}, {"while": [{"fact": "held", "op": "<=", "r": 3}, {"src": "rsi:2~s/1D", "what": "above", "obj": {"num": 70}}]}]}
    held_bad = []
    for rr in ({"buy": [{"while": [{"fact": "held", "op": ">=", "r": 2}]}], "sell": [{"while": [{"fact": "held", "op": ">=", "r": 2}]}]},
               {"buy": held_ok["buy"], "sell": [{"while": [{"fact": "held", "op": "=", "r": 2}]}]},
               {"buy": held_ok["buy"], "sell": [{"while": [{"fact": "held", "op": ">=", "r": 2, "res": "1parsec"}]}]}):
        try:
            check(rr)
        except ValueError as e:
            held_bad.append(str(e))
    chk("THE POSITION HELD: a sell line held at least 10 candles of 1 day, or at most 3 of the chart's beside a level - accepted; refused in a buy line, "
        "with an unknown comparison, with candles of no size", check(held_ok) is held_ok and len(held_bad) == 3 and all("the position held only on a sell line" in b for b in held_bad), held_bad)
    print("RESULT: " + ("ALL PASS" if not fails else "%d FAILURES: %s" % (len(fails), fails)))
    return not fails


if __name__ == "__main__":
    if "--selftest" in sys.argv:
        sys.exit(0 if _selftest() else 1)
