"""THE RULE LAYER (indicator first): a strategy is BUY lines and SELL lines written in
what the indicators on the chart can say.

THE LANGUAGE. A rule is lines; the lines are alternatives (OR). A line is at most one WHEN (an event: the moment to act) and any number of
WHILE conditions, all of which must hold (AND); any condition can be negated (NOT). A line of conditions alone means "be in whenever
they hold".

  rule   = {"buy": [line, ...], "sell": [line, ...]}
  line   = {"when": clause, "while": [cond, ...]}                    either part may be left out, not both
  clause = {"src": <an indicator's spec>, "what": <a word of its family>, "obj": {"num": x} | {"src": <another line's spec>}}
                                                                     obj only where the word takes one: a number, or a line comparable
                                                                     with it (comparable)
  cond   = clause + {"not": bool}
         | {"fact": "lost" | "paid", "not": bool}                    the strategy's own last closed trade
         | {"fact": "delay", "op": "<=" | ">=", "r": n, "not": bool} the swing event's delay in candles (a line whose when is a swing event)
         | {"fact": "held", "op": "<=" | ">=", "r": n, "res": size?, "not": bool} the position held: the closes of candles of `res` (the
                                                                     chart's when none) since the buy filled - a sell line's (2026-10-15)

THE VOCABULARY - each indicator family's own words (WORDS), the one list the editor offers and the engine runs (rule_strategy):
  swings      when: turns up, turns down, breaks up, breaks down - the swing structure's events, at their price levels (they can rest);
              while: in an up-swing (from the close that confirms an up-turn to the close that confirms the next down-turn), in a
              down-swing (the reverse) - none before the first turn is confirmed
  macd        when: the line crosses above / below the signal, above / below zero; while: the line above / below the signal, above /
              below zero
  the chart's own lines (2026-10-15: price, volume, dollar volume ready without adding anything - close, volume, dollars)
              when: crosses above / below a number; while: above / below a number - a number alone: the line a rule compares them with is
              the added one, which names them as its source
  price line  (sma, ema, kama, vwema, wma, hull - an average, in its source's units: the price, or the line it is of, sma:20(dollars))
              when: its source crosses above / below it, it crosses above / below a number or another line measuring the same; while:
              its source above / below it, it above / below a number or another line measuring the same
  level       (rsi, connors rsi, ibs, adx, chop, cmf, atr, range %, $ volume, beta, wiggle, a ratio of two indicators) when: crosses above / below a
              number or another line of its kind; while: above / below a number or another line of its kind
  A LINE AGAINST ANOTHER LINE (2026-10-09): two
  lines are COMPARABLE when they measure the same thing (measures) - price lines of the same security (the chart's own, or the same
  ticker's on another source: SPY's lines with SPY's, never with AAPL's price), a level with its own kind (RSI 14 with RSI 28 - a level in
  its security's price, the ATR, only on the same security); each read at its own candles as known at the rule's close (EMA 50 daily
  against EMA 20 weekly: the week as of its last completed one), the rule checking at the finest of them. Not words (2026-10-05, the
  call): rising / falling - nothing has measured them.
WHAT THE WORDS MEAN, at a candle's close t, from values known at that close (the candle before t is t-1): crosses above = at or below at
t-1 and above at t; above = above at t; the price = the candle's close. A value not known yet satisfies nothing, negated or not. Only the
swing events have a price level before the candle trades, so only they can rest as orders.

THE RUNNING IS THE ENGINE'S (library/rule_strategy.py); the execution is stated beside the rule (the spec's ~x suffix,
library/engine_chart.split_rule). This module is the language alone: its words, its check (loud on anything it does not say) and its spec.
A rule written before the vocabulary (lines of "on" / "if") is refused: remove the strategy and add it again (the no-scaffolding rule).

Run the rigs: python library/rules.py --selftest
"""
import sys


OPS = {">": lambda a, b: a > b, "<": lambda a, b: a < b, ">=": lambda a, b: a >= b, "<=": lambda a, b: a <= b}
TRADE_FACTS = ("lost", "paid")
SWING_EVENTS = ("upturn", "downturn", "breakup", "breakdown")

# each family's words: what -> (the words shown, the object it takes: None | "number" | "line" | "number|line"); a when-word is a moment
# ("crosses above": true on one candle), a while-word a state ("is above": true as long as it holds) - the editor shows the two groups
WORDS = {
    "swings": {"when": {"upturn": ("turns up", None), "downturn": ("turns down", None), "breakup": ("breaks up", None), "breakdown": ("breaks down", None)},
               "while": {"up_swing": ("is in an up-swing", None), "down_swing": ("is in a down-swing", None)}},
    "macd": {"when": {"cross_up_signal": ("line crosses above the signal", None), "cross_down_signal": ("line crosses below the signal", None),
                      "cross_up_zero": ("line crosses above zero", None), "cross_down_zero": ("line crosses below zero", None)},
             "while": {"above_signal": ("line is above the signal", None), "below_signal": ("line is below the signal", None),
                       "above_zero": ("line is above zero", None), "below_zero": ("line is below zero", None)}},
    "price_line": {"when": {"price_cross_up": ("the price crosses above it", None), "price_cross_down": ("the price crosses below it", None),
                            "cross_up": ("crosses above", "number|line"), "cross_down": ("crosses below", "number|line")},
                   "while": {"price_above": ("the price is above it", None), "price_below": ("the price is below it", None),
                             "above": ("is above", "number|line"), "below": ("is below", "number|line")}},   # "the price" is its source: the page names an average's own (the volume, ATR 14)
    "base": {"when": {"cross_up": ("crosses above", "number"), "cross_down": ("crosses below", "number")},
             "while": {"above": ("is above", "number"), "below": ("is below", "number")}},
    "level": {"when": {"cross_up": ("crosses above", "number|line"), "cross_down": ("crosses below", "number|line")},
              "while": {"above": ("is above", "number|line"), "below": ("is below", "number|line")}},
}
OBJECTS = {"number": "a number", "line": "a line it is comparable with"}   # what a word's object may be: "number", "line" or "number|line"
PRICE_LINES = ("sma", "ema", "kama", "vwema", "wma", "hull")
BASE_LINES = {"close": ("price", True), "volume": ("volume", True), "dollars": ("dollars", False)}   # the chart's own lines: what each measures, and whether that is its security's own (shares, a price) or any security's (dollars)
LEVELS = ("rsi", "crsi", "ibs", "adx", "chop", "cmf", "atr", "rangepct", "dvol", "beta", "wiggle")
PRICED_LEVELS = ("atr",)                             # a level measured in its security's price: compared only on the same security
RATIO_SEP = "~/~"                                    # indicators.RATIO_SEP: a ratio of two indicators is a level


def family(spec):
    """The family whose words an indicator speaks, read off its spec's name (indicators.spec_name: a spec may have no parameters - wiggle)
    - None for one that speaks none."""
    import indicators as _ind
    if not isinstance(spec, str):
        return None
    if RATIO_SEP in spec:
        return "level"
    name = _ind.spec_name(spec) or ""
    if name in BASE_LINES and _ind.split_of(_ind.split_source(spec)[0])[1] is None and spec.split("~")[0] == name:
        return "base"
    if name.startswith("swings"):
        return "swings"
    if name == "macd":
        return "macd"
    if name in PRICE_LINES:
        return "price_line"
    if name in LEVELS:
        return "level"
    return None


def measures(spec, chart=None):
    """WHAT A LINE MEASURES (2026-10-09): two lines are comparable when they measure the same thing. ("price", security) - a price line:
    its security's price, its source's (~s) or the chart's; (name, security) - a level in its security's price (PRICED_LEVELS); (name,) - a
    level that is its own kind of number (RSI is RSI on any security); None - a line nothing compares with (a ratio: its units are its
    operands'; swings, MACD). `chart` = the chart's security; None when not known (a line with no source then measures the chart's,
    whichever that is)."""
    import indicators as _ind
    f = family(spec)
    if f not in ("price_line", "level", "base") or RATIO_SEP in spec:
        return None
    base, tk, _res = _ind.split_source(spec)
    sec = tk or chart
    if f == "base":
        what, own = BASE_LINES[_ind.spec_name(base)]
        return (what, sec) if own else (what,)
    src_line = _ind.split_of(_ind.split_deriv(base)[0])[1]
    if f == "price_line":                                       # an average measures what its source measures (2026-10-15): the price, or the line it is of
        if src_line is None:
            return ("price", sec)
        m_ = _ind._OPERAND.match(src_line.strip())
        return None if m_.group(2) else measures(m_.group(1), sec)
    name = _ind.spec_name(base)
    return (name, sec) if name in PRICED_LEVELS else (name,)


def comparable(a, b, chart=None):
    """May a rule compare line `a` with line `b` (crosses above, above ...)? Two different lines that measure the same thing (measures).
    With the chart not known, a line with no source may be any security's: only the chart's engine (rule_strategy.facts with the chart)
    can refuse it."""
    if a == b or family(a) == "base" or family(b) == "base":      # the chart's own lines compare with a number; the added line names them as its source
        return False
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


def _clause_ok(c, part, negatable, chart=None):
    allowed = {"src", "what", "obj"} | ({"not"} if negatable else set())
    if not isinstance(c, dict) or set(c) - allowed or "src" not in c or "what" not in c:
        return "a %s is an indicator, one of its words and its object: %r" % (part, c)
    f = family(c["src"])
    if f is None:
        return "%r speaks no words a rule can use" % c["src"]
    w = WORDS[f][part].get(c["what"])
    if w is None:
        return "%r is not a %s of %s (%s)" % (c["what"], part, c["src"], ", ".join(WORDS[f][part]) or "it has none")
    kinds = w[1].split("|") if w[1] else []
    obj = c.get("obj")
    if not kinds:
        return None if obj is None else "%r takes no object: %r" % (c["what"], c)
    num = "number" in kinds and isinstance(obj, dict) and set(obj) == {"num"} and isinstance(obj["num"], (int, float)) and not isinstance(obj["num"], bool)
    line = "line" in kinds and isinstance(obj, dict) and set(obj) == {"src"} and isinstance(obj["src"], str)
    if not (num or line):
        return "%r takes %s: %r" % (c["what"], " or ".join(OBJECTS[k] for k in kinds), c)
    if line and not comparable(c["src"], obj["src"], chart):
        return "%s and %s do not measure the same thing - a line is compared only with a line it is comparable with (the same security's price; a level of its own kind)" % (c["src"], obj["src"])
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
    chk("each indicator's family read off its spec: swings, macd, a price line, a level, a ratio; one that speaks none; a spec with no parameters (wiggle) and one on another source",
        [family(s) for s in ("swingscl:10", "macd:12,26,9", "sma:200", "rsi:14", "rangepct:21~/~wiggle", "boll:20,2", "wiggle", "wiggle~sSPY@2018-01-02/1W", "sma:20~sSPY@2018-01-02/1W")]
        == ["swings", "macd", "price_line", "level", "level", None, "level", "level", "price_line"])
    v = vocabulary("macd:12,26,9")
    chk("the vocabulary of MACD: its whens and whiles with their words; an indicator with none gets none",
        v["family"] == "macd" and ["cross_up_signal", "line crosses above the signal", None] in v["when"] and ["above_signal", "line is above the signal", None] in v["while"] and vocabulary("boll:20,2") is None, v)
    chk("no family says rising / falling; a price line speaks of its source (the price) and of a number or another line (2026-10-15: a number too - a dollar-volume floor); a level of a number or another line; swings have their two states",
        not any(w in ("rising", "falling", "hist_rising", "hist_falling") for f_ in WORDS.values() for part_ in f_.values() for w in part_)
        and vocabulary("sma:200")["while"] == [["price_above", "the price is above it", None], ["price_below", "the price is below it", None], ["above", "is above", "number|line"], ["below", "is below", "number|line"]]
        and [w[0] for w in vocabulary("sma:200")["when"]] == ["price_cross_up", "price_cross_down", "cross_up", "cross_down"]
        and vocabulary("rsi:14")["when"] == [["cross_up", "crosses above", "number|line"], ["cross_down", "crosses below", "number|line"]]
        and [w[0] for w in vocabulary(SW)["while"]] == ["up_swing", "down_swing"])
    A, S1, S2 = "AAPL@2018-01-02", "~sSPY@2018-01-02/1W", "~sSPY@2018-01-02"
    pairs = [("ema:50", "sma:200", A, True), ("ema:50", "ema:20~s/1W", A, True), ("ema:50", "ema:20" + S1, A, False), ("ema:50", "ema:20" + S1, "SPY@2018-01-02", True),
             ("ema:50" + S2, "sma:200" + S1, A, True), ("rsi:14", "rsi:28", A, True), ("rsi:14", "rsi:14" + S1, A, True), ("rsi:14", "adx:14", A, False),
             ("atr:14", "atr:28", A, True), ("atr:14", "atr:14" + S1, A, False), ("ema:50", "rsi:14", A, False), ("ema:50", "ema:50", A, False),
             ("rangepct:21~/~wiggle", "rangepct:63~/~wiggle", A, False), ("macd:12,26,9", "macd:5,35,5", A, False), ("ema:50", "ema:20" + S1, None, True)]
    got = [comparable(a, b, ch) for a, b, ch, _ in pairs]
    chk("comparable: price lines of the same security (the chart's own at any candle size; SPY's with SPY's - and on SPY's own chart a line with no source is SPY's), a level with its own kind on any security (RSI 14 with SPY's weekly RSI), the ATR only on its own security; never a price line with a level, a line with itself, a ratio or MACD; with the chart not known a line with no source may be any security's",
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
    chk("loud: a price line against a level; against another security's price; a price line's cross given nothing; an object with both a line and a number - each an error naming why",
        len(loud2) == 4 and "do not measure the same thing" in loud2[0] and "do not measure the same thing" in loud2[1], loud2)
    # THE CHART'S OWN LINES AND AN AVERAGE OF A LINE (2026-10-15)
    fam = [family(x) for x in ("close", "volume", "dollars", "sma:20(volume)", "sma:20(atr:14)", "rsi:14(volume)", "volume~sQQQ")]
    ms = [measures(x, A) for x in ("close", "volume", "dollars", "sma:20(volume)", "sma:20(dollars)", "sma:20(atr:14)", "ema:9(sma:20(volume))", "sma:9(macd:12,26,9:hist)", "rsi:14(volume)")]
    chk("the chart's own lines (price, volume, dollar volume) are a family of their own; an average of a line is a price line, an RSI of volume a level; what "
        "each measures - an average measures its source (volume on its security, dollars on any, ATR on its security, nested through), a MACD line nothing, an RSI is RSI",
        fam == ["base", "base", "base", "price_line", "price_line", "level", "base"]
        and ms == [("price", A), ("volume", A), ("dollars",), ("volume", A), ("dollars",), ("atr", A), ("volume", A), None, ("rsi",)], (fam, ms))
    base_ok, base_bad = [], []
    for rr in ({"buy": [{"when": {"src": "dollars", "what": "cross_up", "obj": {"num": 50}}, "while": [{"src": "sma:20(dollars)", "what": "above", "obj": {"num": 50}}]}], "sell": [dn]},
               {"buy": [{"when": {"src": "sma:20(volume)", "what": "price_cross_up"}, "while": [{"src": "sma:20(dollars)", "what": "above", "obj": {"src": "sma:50(dollars)"}}]}], "sell": [dn]}):
        try:
            base_ok.append(check(rr, A) is rr)
        except ValueError as e:
            base_ok.append(str(e))
    for rr in ({"buy": [{"when": {"src": "close", "what": "cross_up", "obj": {"src": "sma:20"}}}], "sell": [dn]},
               {"buy": [{"when": {"src": "sma:20", "what": "cross_up", "obj": {"src": "close"}}}], "sell": [dn]},
               {"buy": [{"when": {"src": "sma:20(volume)", "what": "cross_up", "obj": {"src": "sma:20"}}}], "sell": [dn]}):
        try:
            check(rr, A)
        except ValueError as e:
            base_bad.append(str(e))
    chk("rules on the new lines: dollar volume crossing above $50M while its SMA 20 is above $50M (a floor); the volume crossing above its SMA 20 while SMA 20 of "
        "dollar volume is above SMA 50 of dollar volume - accepted. Refused by name: price against an added line (the added line names price as its source), "
        "an added line against price itself, an average of volume against an average of price",
        base_ok == [True, True] and len(base_bad) == 3, (base_ok, base_bad))
    good = {"buy": [{"when": {"src": "macd:12,26,9", "what": "cross_up_signal"}, "while": [{"src": "sma:200", "what": "price_above"}, {"src": "rsi:14", "what": "below", "obj": {"num": 70}, "not": True}]},
                    {"while": [{"src": SW, "what": "up_swing"}, {"src": "ema:20", "what": "price_above"}]}],
            "sell": [{"when": {"src": "rsi:14", "what": "cross_down", "obj": {"num": 50}}}, dict(dn, **{"while": [{"fact": "delay", "op": "<=", "r": 3}, {"fact": "lost", "not": True}]})]}
    chk("a rule in every word kind is accepted: a MACD cross with a price line and a negated level as conditions, a line of conditions alone (in an up-swing, the price above an EMA), a level's cross, a swing event with its delay and a trade fact",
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
               {"buy": [{"while": [{"src": "rsi:14", "what": "rising"}]}], "sell": [dn]}):
        try:
            check(rr)
        except ValueError as e:
            bad.append(str(e))
    chk("loud: no sell side; a word the swings do not say; an empty line; a level's cross with no number; a price line crossing a line it is not comparable with; MACD's cross given an object; an indicator with no words; a while used as a when (in an up-swing); a delay on a line whose when is not a swing event; a rule written before the vocabulary; an execution inside the rule; rising (not a word) - each an error",
        len(bad) == 12 and "before the rules' vocabulary" in bad[9], bad)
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
