"""THE RULE LAYER (indicator first): a strategy is BUY lines and SELL lines written in
what the indicators on the chart can say.

THE LANGUAGE. A rule is lines; the lines are alternatives (OR). A line is at most one WHEN (an event: the moment to act) and any number of
WHILE conditions, all of which must hold (AND); any condition can be negated (NOT). A line of conditions alone means "be in whenever
they hold".

  rule   = {"buy": [line, ...], "sell": [line, ...]}
  line   = {"when": clause, "while": [cond, ...]}                    either part may be left out, not both
  clause = {"src": <an indicator's spec>, "what": <a word of its family>, "obj": {"num": x}}  obj only where the word takes a number
  cond   = clause + {"not": bool}
         | {"fact": "lost" | "paid", "not": bool}                    the strategy's own last closed trade
         | {"fact": "delay", "op": "<=" | ">=", "r": n, "not": bool} the swing event's delay in candles (a line whose when is a swing event)

THE VOCABULARY - each indicator family's own words (WORDS), the one list the editor offers and the engine runs (rule_strategy):
  swings      when: turns up, turns down, breaks up, breaks down - the swing structure's events, at their price levels (they can rest);
              while: in an up-swing (from the close that confirms an up-turn to the close that confirms the next down-turn), in a
              down-swing (the reverse) - none before the first turn is confirmed
  macd        when: the line crosses above / below the signal, above / below zero; while: the line above / below the signal, above /
              below zero
  price line  (sma, ema, kama, vwema, wma, hull) when: the price crosses above / below it; while: the price above / below it
  level       (rsi, adx, chop, cmf, atr, range %, $ volume, beta, wiggle, a ratio of two indicators) when: crosses above / below a
              number; while: above / below a number
  Not words (2026-10-05): a line against another line, and rising / falling - nothing has measured them.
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

# each family's words: what -> (the words shown, the object it takes: None | "number")
WORDS = {
    "swings": {"when": {"upturn": ("turns up", None), "downturn": ("turns down", None), "breakup": ("breaks up", None), "breakdown": ("breaks down", None)},
               "while": {"up_swing": ("in an up-swing", None), "down_swing": ("in a down-swing", None)}},
    "macd": {"when": {"cross_up_signal": ("line crosses above the signal", None), "cross_down_signal": ("line crosses below the signal", None),
                      "cross_up_zero": ("line crosses above zero", None), "cross_down_zero": ("line crosses below zero", None)},
             "while": {"above_signal": ("line above the signal", None), "below_signal": ("line below the signal", None),
                       "above_zero": ("line above zero", None), "below_zero": ("line below zero", None)}},
    "price_line": {"when": {"price_cross_up": ("the price crosses above it", None), "price_cross_down": ("the price crosses below it", None)},
                   "while": {"price_above": ("the price above it", None), "price_below": ("the price below it", None)}},
    "level": {"when": {"cross_up": ("crosses above", "number"), "cross_down": ("crosses below", "number")},
              "while": {"above": ("above", "number"), "below": ("below", "number")}},
}
PRICE_LINES = ("sma", "ema", "kama", "vwema", "wma", "hull")
LEVELS = ("rsi", "adx", "chop", "cmf", "atr", "rangepct", "dvol", "beta", "wiggle")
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
    if name.startswith("swings"):
        return "swings"
    if name == "macd":
        return "macd"
    if name in PRICE_LINES:
        return "price_line"
    if name in LEVELS:
        return "level"
    return None


def vocabulary(spec):
    """What the editor offers for an indicator: {"family", "when": [[what, words, obj]], "while": [...]} - or None when it speaks none."""
    f = family(spec)
    if f is None:
        return None
    return {"family": f, "when": [[w, t, o] for w, (t, o) in WORDS[f]["when"].items()], "while": [[w, t, o] for w, (t, o) in WORDS[f]["while"].items()]}


def _clause_ok(c, part, negatable):
    allowed = {"src", "what", "obj"} | ({"not"} if negatable else set())
    if not isinstance(c, dict) or set(c) - allowed or "src" not in c or "what" not in c:
        return "a %s is an indicator, one of its words and its object: %r" % (part, c)
    f = family(c["src"])
    if f is None:
        return "%r speaks no words a rule can use" % c["src"]
    w = WORDS[f][part].get(c["what"])
    if w is None:
        return "%r is not a %s of %s (%s)" % (c["what"], part, c["src"], ", ".join(WORDS[f][part]) or "it has none")
    need = w[1]
    obj = c.get("obj")
    if need is None and obj is not None:
        return "%r takes no object: %r" % (c["what"], c)
    if need == "number" and not (isinstance(obj, dict) and set(obj) == {"num"} and isinstance(obj["num"], (int, float)) and not isinstance(obj["num"], bool)):
        return "%r takes a number: %r" % (c["what"], c)
    return None


def check(rule):
    """Loud on anything the language does not say - a silently ignored condition is a lie."""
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
                bad = _clause_ok(wh, "when", False)
                if bad:
                    raise ValueError(bad)
            swing_when = wh is not None and family(wh["src"]) == "swings"
            for c in ln.get("while") or []:
                if isinstance(c, dict) and "fact" in c:
                    if c["fact"] in TRADE_FACTS:
                        ok = not (set(c) - {"fact", "not"})
                    elif c["fact"] == "delay":
                        ok = swing_when and c.get("op") in ("<=", ">=") and isinstance(c.get("r"), (int, float)) and not (set(c) - {"fact", "op", "r", "not"})
                    else:
                        ok = False
                    if not ok:
                        raise ValueError("bad fact %r (the last trade lost / paid; the delay only on a line whose when is a swing event)" % (c,))
                else:
                    bad = _clause_ok(c, "while", True)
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
        v["family"] == "macd" and ["cross_up_signal", "line crosses above the signal", None] in v["when"] and ["above_signal", "line above the signal", None] in v["while"] and vocabulary("boll:20,2") is None, v)
    chk("no family says rising / falling or compares a line with another line; a price line speaks of the price alone; swings have their two states",
        not any(w in ("rising", "falling", "hist_rising", "hist_falling") or o_ == "line" for f_ in WORDS.values() for part_ in f_.values() for w, (_t, o_) in part_.items())
        and [w[0] for w in vocabulary("sma:200")["while"]] == ["price_above", "price_below"] and [w[0] for w in vocabulary("sma:200")["when"]] == ["price_cross_up", "price_cross_down"]
        and [w[0] for w in vocabulary(SW)["while"]] == ["up_swing", "down_swing"])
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
               {"buy": [{"when": {"src": "sma:20", "what": "cross_up", "obj": {"src": "sma:50"}}}], "sell": [dn]},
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
    chk("loud: no sell side; a word the swings do not say; an empty line; a level's cross with no number; a price line crossing another line (not a word); MACD's cross given an object; an indicator with no words; a while used as a when (in an up-swing); a delay on a line whose when is not a swing event; a rule written before the vocabulary; an execution inside the rule; rising (not a word) - each an error",
        len(bad) == 12 and "before the rules' vocabulary" in bad[9], bad)
    print("RESULT: " + ("ALL PASS" if not fails else "%d FAILURES: %s" % (len(fails), fails)))
    return not fails


if __name__ == "__main__":
    if "--selftest" in sys.argv:
        sys.exit(0 if _selftest() else 1)
