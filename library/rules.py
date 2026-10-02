"""THE RULE LAYER: a strategy is a BUY rule and a SELL rule written in what the chips on the chart can say.

THE LANGUAGE. A rule is a list of LINES; the lines are alternatives (OR). A line is at most one EVENT and any number of CONDITIONS,
all of which must hold (AND); any condition can be negated (NOT). Every and/or/not combination can be written this way.

  rule  = {"buy": [line, ...], "sell": [line, ...]}
  line  = {"on": event | None, "if": [cond, ...]}
  event = {"src": <a swings chip's spec, e.g. "swingswig:2b">, "ev": "upturn" | "downturn" | "breakup" | "breakdown"}
  cond  = {"l": operand, "op": ">" | "<" | ">=" | "<=", "r": operand, "not": bool}      a value against a value or a number
        | {"fact": "lost" | "paid", "not": bool}                                          the strategy's own last closed trade
        | {"evfact": "delay", "op": ..., "r": number, "not": bool}                        a fact of the line's own event
  operand = {"price": "close"} | {"src": <any chip's spec>, "col": <column, for a chip with several>} | {"num": x}

THE VOCABULARY: a swings chip says EVENTS, any line-like chip a VALUE per candle, a trade FACTS of the strategy's own last trade.
THE RUNNING IS THE ENGINE'S (2026-10-03, library/rule_strategy.py): the strategy chip states its execution beside the rule - its entry and
exits, resting | next_open | at_close, as a swing strategy does (the spec's ~x suffix, library/engine_chart.split_rule) - and the engine
reads its words one closed candle at a time and fills its orders by the one price law. This module is the language alone: its grammar,
its check (loud on anything it does not say) and its spec.

Run the rigs: python library/rules.py --selftest
"""
import sys


OPS = {">": lambda a, b: a > b, "<": lambda a, b: a < b, ">=": lambda a, b: a >= b, "<=": lambda a, b: a <= b}
SWING_EVENTS = ("upturn", "downturn", "breakup", "breakdown")
EVENT_FACTS = ("delay",)
TRADE_FACTS = ("lost", "paid")


# ---------------------------------------------------------------- reading a rule ---
def check(rule):
    """Loud on anything the language does not say - a silently ignored condition is a lie."""
    if set(rule) - {"buy", "sell"}:
        raise ValueError(f"a rule is its buy and sell lines - its execution is stated beside it (entry and exits): {sorted(rule)}")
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


# ---------------------------------------------------------------- the spec ---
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


# ---------------------------------------------------------------- the rigs ---
def _selftest():
    fails = []

    def chk(name, cond, got=""):
        print(("PASS  " if cond else "FAIL  ") + name + ("" if cond else "  got " + str(got)))
        if not cond:
            fails.append(name)
    SW = "swings:10b"
    up, dn = ({"on": {"src": SW, "ev": e}} for e in ("upturn", "downturn"))
    turn = {"buy": [up], "sell": [dn]}
    sp_ = encode(turn)
    chk("the spec round-trips through base64url", decode(sp_) == turn, sp_)
    bad_spec = 0
    for sp2 in ("rule:!!!b", "rule:" + sp_[5:-1] + "d", encode({"buy": [up]})[:-1] + "b"):
        try:
            decode(sp2)
        except ValueError:
            bad_spec += 1
    chk("an unreadable spec, one without its unit letter, and a rule with no sell side are each refused", bad_spec == 3, bad_spec)
    bad = 0
    for rr in ({"buy": [up]}, {"buy": [{"on": {"src": SW, "ev": "sideways"}}], "sell": [dn]}, {"buy": [{"if": []}], "sell": [dn]}, {"buy": [dict(up, **{"if": [{"l": {"price": "close"}, "op": "~", "r": {"num": 1}}]})], "sell": [dn]},
               {"buy": [{"if": [{"evfact": "delay", "op": "<=", "r": 2}]}], "sell": [dn]}, {"buy": [up], "sell": [dn], "exec": "open"}):
        try:
            check(rr)
        except ValueError:
            bad += 1
    chk("loud: a missing sell rule, an unknown event, an empty line, an unknown comparator, an event fact on a line with no event, an execution written inside the rule - each is an error", bad == 6, bad)
    print("RESULT: " + ("ALL PASS" if not fails else "%d FAILURES: %s" % (len(fails), fails)))
    return not fails


if __name__ == "__main__":
    if "--selftest" in sys.argv:
        sys.exit(0 if _selftest() else 1)
