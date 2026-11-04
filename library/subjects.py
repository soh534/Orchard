"""WHAT EACH SUBJECT TAKES (2026-11-04, for every menu: nothing a person can select may be meaningless or undefined for its subject). /vocab?subjects=1 serves, for each kind of
subject a person can read a line of (a name, a group, a sector, a lifelong circle, a universe, a tile of the map or the List), every thing the menus can offer - the parts of a candle, the saved lines, the
machines, what swings read, how a line is read (as is, its rank), the book's lines, what a tile can show - each either taken or not, and for each thing not taken the reason in words. The page builds every menu from this and nothing else. What a
comparison's object may be depends on the line picked, not the kind: that stays the per-line /vocab?s=<spec> and its measures.

WHAT A SUBJECT IS IN THE WORLD: a name is a security with whole candles of its own. A group (a cluster, a basket, a supercluster), a sector and a lifelong circle have one thing of their own, their line: its
close and its open; they have no high or low, and every other number is their members', an amount added up and a rate averaged (rules.group_take, the rule of 2026-11-02). A universe has one line, its breadth.

THE SET IS DERIVED FROM THE READERS, NEVER KEPT BESIDE THEM: `taken`, `how` and `why` are what the language says when it is asked (rules.group_take, the vocabulary's refusals), so the server cannot offer what it
would refuse. Everything the registry and the saved lines hold is here by construction; a machine with no words of its own is named as not offered, so a new one fails the rig until it has them.

  subjects() -> {"stamp": moves when a saved line changes, "kinds": {kind: {"words", "parts", "lines", "machines", "swings", "read_as", "book", "comparisons"}}}; the tile's kind holds "measures" and "lines"
  an item: {"key", "words", "taken": bool, "why" when it is not, "how": 'own' | 'line' | 'sum' | 'mean', "reads": 'c' | 'bar' | 'composite' (a machine), "rule": whether a rule can say it, "why_rule" when not, "family", "params", "rank": whether its place among its peers means anything, "why_rank" when not}

Run: python subjects.py --selftest"""
import hashlib
import json
import sys

import indicators as I
import lines as LN
import rule_strategy as RS
import rules as RL

KINDS = {"name": "a name", "group": "a group", "sector": "a sector", "lifelong": "a lifelong circle", "universe": "a universe"}   # what a line is read of
TILE = "tile"                                            # a tile of a set: what the map's two boxes and the List's measure can show
GROUPS = ("group", "sector", "lifelong")                 # the subjects whose one thing of their own is a line
PARTS = {"open": "open", "high": "high", "low": "low", "close": "close", "volume": "volume", "dollars": "dollar volume", "flow": "money flow"}
MACHINES = {"dvol": "$ volume", "adx": "ADX", "atr": "ATR", "beta": "beta vs SPY", "boll": "Bollinger", "cmf": "CMF", "cmffine": "CMF (fine)", "streak": "candle streak", "chop": "choppiness index",
            "crsi": "Connors RSI", "ibs": "IBS", "ema": "EMA", "impact": "impact λ", "kama": "KAMA", "macd": "MACD", "rangepct": "range %", "ret": "return", "rsi": "RSI", "secavg": "sector avg",
            "secspy": "sector vs SPY", "sma": "SMA", "spectrum": "spectrum EMA", "align": "spectrum alignment", "subavg": "subsector avg", "subsec": "subsector vs sector", "sum": "sum over n candles",
            "vwema": "VWEMA", "rbeta": "vs market β", "rsec": "vs sector", "rspy": "vs SPY", "rsub": "vs subsector", "nvwap": "VWAP (net $)", "rvwap": "VWAP (range)", "wiggle": "wiggle (lifetime)"}   # the add row's words
NOT_OFFERED = {"close", "open", "high", "low", "volume", "dollars", "flow",     # the candle's parts: PARTS offers them
               "hull", "wma", "kalman", "lag", "poly", "std", "effort", "effpct", "fmacd", "frate", "offex"}   # machines a saved line or a measure is built of, never offered by themselves
COMPOSITES = {"deriv": "derivative", "ratio": "ratio of two chips", "sweff": "swing efficiency", "swings": "swings (zigzag)", "rspec": "vs spectrum", "swturn": "swing turn", "swbreak": "swing break", "rule": "buy / sell rules"}
SWINGS = {"hl": "highs and lows", "cl": "closes", "vw": "VWAP"}
BOOK = {"position:entry": "entry price", "position:sold": "share sold", "position:held": "candles held", "trade:gain": "gain %"}   # the book's lines: rules.BOOK says what each measures and whose it is
TILE_MEASURES = {"marketcap": ("Market cap", {"signed": False, "window": False}), "return": ("Return (window)", {"signed": True, "window": True}), "price": ("Price", {"signed": False, "window": False}),
                 "dollarvol": ("Dollar volume (window)", {"signed": False, "window": True}), "dvspike": ("$vol spike (loudest day)", {"signed": False, "window": True}),
                 "align": ("Spectrum alignment (window = max period)", {"signed": False, "window": True, "zero_ok": True}), "alignvel": ("Alignment slope (day over day; window = max period)", {"signed": True, "window": True}),
                 "alignacc": ("Alignment concavity (day vs prior day; window = max period)", {"signed": True, "window": True}), "cmf": ("Money flow (CMF, window)", {"signed": True, "window": True}),
                 "netflow": ("Net flow ($, window)", {"signed": True, "window": True}), "rsdown": ("RS on red days (vs SPY)", {"signed": True, "window": True}), "rsup": ("RS on up days (vs SPY)", {"signed": True, "window": True}),
                 "beta": ("Beta vs SPY (window)", {"signed": True, "window": True}), "ownvol": ("Own-news vol (ex-market, window)", {"signed": False, "window": True}), "volregime": ("Vol regime (21d \u00f7 252d vol)", {"signed": False, "window": False}),
                 "mom121": ("12-1 momentum (year, skip last month)", {"signed": True, "window": False}), "vwapdist": ("Price vs window VWAP", {"signed": True, "window": True}), "pocdist": ("Dist from point of control (\u00f7 its volatility)", {"signed": True, "window": True}),
                 "pocpct": ("Dist from point of control (%)", {"signed": True, "window": True}), "leadage": ("Leader age (months in top return \u2155)", {"signed": False, "window": False, "zero_ok": True}),
                 "composite": ("Ledger composite (mom \u2212 stretch \u2212 volbreak \u2212 ext)", {"signed": True, "window": False}), "pe": ("P/E (ttm)", {"signed": True, "window": False, "inv": True}),
                 "rsrsp": ("RS vs RSP (window)", {"signed": True, "window": True}), "rscrowd": ("RS vs crowd (window)", {"signed": True, "window": True}), "cmw": ("Co-move weight (ego)", {"signed": False, "window": False})}
NO_FUND = {"marketcap": "a fund has no shares", "pe": "a fund has no earnings", "composite": "a fund has no earnings", "leadage": "a fund has no earnings"}   # what a fund does not have: not taken while a set holds funds

NO_HIGH_LOW = RL.NO_HIGH_LOW
NO_VWAP = "the VWAP input reads a security's trades: a group average or an own-moves lens has none"
NO_CANDLE = "a universe has no candle of its own: read its breadth, or a name's place in it"
NO_UNIVERSE_LINE = "a universe has one line of its own, its breadth: read a name's place in it instead"
NOT_A_NAME = "a name is no lifelong circle: this reads the lifelong clusters a strategy trades"
NOT_A_MEMBER = "a %s is no member of a universe: read its place among its own kind"
NO_WORDS = "it has no words a rule can use"


def _usual(name):
    """A machine at its usual numbers, as a spec."""
    ps = I.PARAMS.get(name, [])
    return name + (":" + ",".join(str(p[1]) for p in ps) if ps else "")


def _rule(spec):
    """Can a rule say this line, and if not why: (True, None) or (False, the words)."""
    v = RS.vocabulary(spec)
    if v is None:
        return False, NO_WORDS
    if "refused" in v:
        return False, v["refused"]
    return True, None


def _taken(kind, spec):
    """How this subject takes the line: (True, how, None) or (False, None, the words)."""
    if kind == "name":
        return True, "own", None
    if kind in GROUPS:
        try:
            return True, RL.group_take(spec), None
        except ValueError as e:
            return False, None, str(e)
    if I.reads_bars(spec):
        return False, None, "%s reads whole candles: a universe's line is a share, its closes alone" % I.spoken(spec)
    return True, "line", None


def _item(kind, key, words, spec, params=None):
    """One thing a menu can offer, as this subject takes it."""
    ok, how, why = _taken(kind, spec)
    out = {"key": key, "words": words, "taken": ok}
    if params is not None:
        out["params"] = params
    if not ok:
        out["why"] = why
        return out
    out["how"] = how
    said, why_rule = _rule(spec)
    out["rule"] = said
    if said:
        out["family"] = RL.family(spec)
    else:
        out["why_rule"] = why_rule
    if said or how in ("sum", "mean", "line"):
        no = RL.rank_refusal(spec)
        out["rank"] = no is None
        if no:
            out["why_rank"] = no
    return out


def _parts(kind):
    if kind == "universe":
        return [{"key": k, "words": w, "taken": False, "why": NO_CANDLE} for k, w in PARTS.items()]
    return [_item(kind, k, w, k) for k, w in PARTS.items()]


def _lines(kind):
    out = []
    for k, r in LN.table().items():
        if kind == "universe":
            out.append({"key": k, "words": r["words"], "taken": False, "why": NO_UNIVERSE_LINE})
        else:
            out.append(_item(kind, k, r["words"], LN.usual(k)))
    return out


def _machines(kind):
    """Every machine the add row offers, then what is built of other lines or runs over the subject's own candles (their sides are lines the row already offers). A universe is read by a row of a rule, never
    charted: what a chart adds is not for it."""
    out = [dict(_item(kind, k, w, _usual(k), [list(p) for p in I.PARAMS.get(k, [])]), reads=I.REGISTRY[k][1]) for k, w in MACHINES.items()]
    no_own = {"rspec": "%s compares one security with its spectrum: a group is no security" % COMPOSITES["rspec"]} if kind in GROUPS else {}
    if kind == "universe":
        no_own = {k: "a universe is read by a rule's row, never charted: read its breadth" for k in COMPOSITES}
    return out + [dict({"key": k, "words": w, "reads": "composite", "taken": k not in no_own}, **({"why": no_own[k]} if k in no_own else {})) for k, w in COMPOSITES.items()]


def _book():
    """The book's lines, each saying whose it is: a sell line's, or any line's."""
    return [{"key": k, "words": w, "taken": True, "line": RL.BOOK[k][1]} for k, w in BOOK.items()]


def _swings(kind):
    if kind == "universe":
        return [{"key": k, "words": w, "taken": False, "why": NO_CANDLE} for k, w in SWINGS.items()]
    no = {"hl": NO_HIGH_LOW, "vw": NO_VWAP} if kind in GROUPS else {}
    return [{"key": k, "words": w, "taken": k not in no, **({"why": no[k]} if k in no else {})} for k, w in SWINGS.items()]


def _read_as(kind):
    """How a line of this subject is read: as it is, or as a place among its peers."""
    import dataset_query as dq
    as_is = {"key": "", "words": "as is", "taken": True}
    no_member = RL.CIRCLE_NO_MEMBER if kind == "lifelong" else NOT_A_MEMBER % KINDS[kind].split(" ", 1)[1]
    uni = lambda taken_by_name: [dict({"key": u, "words": "its rank in " + t, "taken": taken_by_name}, **({} if taken_by_name else {"why": no_member})) for u, t in dq.UNIVERSE_WORDS.items()]
    if kind == "name":
        return [as_is] + uni(True) + [{"key": "gin", "words": "its rank inside its group", "taken": True}, {"key": "life", "words": "its rank among the lifelong clusters", "taken": False, "why": NOT_A_NAME}]
    if kind == "lifelong":
        return [as_is] + uni(False) + [{"key": "gin", "words": "its rank inside its group", "taken": False, "why": RL.CIRCLE_NOT_IN_GROUP}, {"key": "life", "words": "its rank among the lifelong clusters", "taken": True}]
    if kind in GROUPS:
        return [as_is] + uni(False) + [{"key": "gamong", "words": "its rank among its kind", "taken": True}]
    return [as_is]


def _comparisons():
    """The language's words, each family's (rules.WORDS): the moment it ... and while it ..., each with the object it takes."""
    return {f: {"when": [[w, t, o] for w, (t, o) in d["when"].items()], "while": [[w, t, o] for w, (t, o) in d["while"].items()]} for f, d in RL.WORDS.items()}


def _tile():
    """What a tile can show: the map's measures (some the language's saved lines, some the world's own facts), each with how it reads, and the saved lines. A fund has no shares or earnings: `no_fund` is why, while a set holds funds."""
    ms = [dict({"key": k, "words": w, "taken": True}, **f, **({"no_fund": NO_FUND[k]} if k in NO_FUND else {})) for k, (w, f) in TILE_MEASURES.items()]
    return {"words": "a tile", "measures": ms, "lines": [{"key": k, "words": r["words"], "taken": True} for k, r in LN.table().items()]}


def subjects():
    """Every kind of subject, each with the whole set it takes, and a stamp that moves when a saved line changes (a new line changes every kind's)."""
    words = _comparisons()
    kinds = {k: {"words": w, "parts": _parts(k), "lines": _lines(k), "machines": _machines(k), "swings": _swings(k), "read_as": _read_as(k), "book": _book() if k != "universe" else [], "comparisons": words} for k, w in KINDS.items()}
    kinds[TILE] = _tile()
    return {"stamp": hashlib.blake2b(json.dumps(LN.table(), sort_keys=True).encode(), digest_size=8).hexdigest(), "kinds": kinds}


def _selftest():
    fails = []

    def chk(name, cond, got=""):
        print(("PASS  " if cond else "FAIL  ") + name + ("" if cond else "  got " + str(got)))
        if not cond:
            fails.append(name)
    R = subjects()
    S = R["kinds"]
    by = lambda kind, sect: {x["key"]: x for x in S[kind][sect]}
    every = [(k, sect, x) for k in KINDS for sect in ("parts", "lines", "machines", "swings", "read_as", "book") for x in S[k][sect]]
    chk("THE SET IS COMPLETE: every kind holds every part, every saved line, every machine offered and every composite", all(
        set(by(k, "parts")) == set(RL.CANDLE_PARTS) and set(by(k, "lines")) == set(LN.table()) and set(by(k, "machines")) == set(MACHINES) | set(COMPOSITES) for k in KINDS))
    chk("...the book's lines are the language's, each saying whose it is; a universe has no book", set(BOOK) == set(RL.BOOK) and by("name", "book")["position:entry"]["line"] == "sell" and by("name", "book")["trade:gain"]["line"] == "any" and S["universe"]["book"] == [], by("name", "book"))
    chk("...a tile's kind says what the map can show, with a fund's reasons", by(TILE, "measures")["netflow"]["signed"] is True and by(TILE, "measures")["pe"]["no_fund"] and set(by(TILE, "lines")) == set(LN.table()), S[TILE]["measures"][:2])
    chk("...every machine of the registry is offered with its words or named as not offered: a new one fails here until it has them", set(I.REGISTRY) <= set(MACHINES) | NOT_OFFERED, sorted(set(I.REGISTRY) - set(MACHINES) - NOT_OFFERED))
    chk("...every part of a candle has its words", set(PARTS) == set(RL.CANDLE_PARTS), sorted(set(PARTS) ^ set(RL.CANDLE_PARTS)))
    chk("NOTHING IS LEFT UNDEFINED: each thing is taken, or not with its reason in words; each has its words", all(x["words"] and (x["taken"] or x.get("why")) for _k, _s, x in every), [(k, s, x["key"]) for k, s, x in every if not (x["words"] and (x["taken"] or x.get("why")))])
    chk("...every machine and saved line at its usual numbers can be asked: none raises", all("why" not in x or "list index" not in x["why"] for _k, _s, x in every))
    n = by("name", "parts")
    chk("A NAME TAKES EVERY PART OF ITS CANDLE, ITS OWN", all(n[p]["taken"] and n[p]["how"] == "own" for p in PARTS), n)
    for kind in GROUPS:
        g = by(kind, "parts")
        chk("%s: ITS CLOSE AND ITS OPEN ARE ITS OWN LINE'S; IT HAS NO HIGH OR LOW; ITS VOLUME, DOLLARS AND MONEY FLOW ARE ITS MEMBERS', ADDED UP" % KINDS[kind].upper(),
            g["close"]["how"] == "line" and g["open"]["how"] == "line" and not g["high"]["taken"] and not g["low"]["taken"] and g["high"]["why"] == NO_HIGH_LOW == g["low"]["why"] and all(g[p]["how"] == "sum" for p in ("volume", "dollars", "flow")), g)
        m = by(kind, "machines")
        chk("...an average of the line is the line's; a rate is its members' mean; an average of each member's own price and the ATR are not taken, each saying why",
            m["sma"]["how"] == "line" and m["ibs"]["how"] == "mean" and m["dvol"]["how"] == "sum" and not m["vwema"]["taken"] and "own price" in m["vwema"]["why"] and not m["atr"]["taken"] and "price" in m["atr"]["why"], {k: m[k] for k in ("sma", "ibs", "dvol", "vwema", "atr")})
        ln = by(kind, "lines")
        chk("...the saved lines as the rule says: net flow added up, CMF averaged, a return the line's own", ln["netflow"]["how"] == "sum" and ln["cmf"]["how"] == "mean" and ln["return"]["how"] == "line", ln)
        sw = by(kind, "swings")
        chk("...swings read its closes alone", sw["cl"]["taken"] and not sw["hl"]["taken"] and not sw["vw"]["taken"], sw)
        chk("...A RANK READS WHAT HAS NO SCALE: its close and an SMA of it are no place among its kind; net flow, a return, a distance to an average are", g["close"]["rank"] is False and "price level" in g["close"]["why_rank"] and m["sma"]["rank"] is False and ln["netflow"]["rank"] is True and ln["return"]["rank"] is True and ln["smadist"]["rank"] is True, (g["close"], ln["netflow"], ln["return"]))
    u = S["universe"]
    chk("A UNIVERSE HAS ITS BREADTH: no candle, no saved line; a machine that reads one series can run over its line, one that reads whole candles says why",
        all(not x["taken"] for x in u["parts"] + u["lines"] + u["swings"]) and by("universe", "machines")["sma"]["taken"] and not by("universe", "machines")["ibs"]["taken"] and "whole candles" in by("universe", "machines")["ibs"]["why"] and not by("universe", "machines")["rule"]["taken"], u["parts"])
    chk("READ AS: a name's rank in a universe, a circle's among the circles and nothing else, never the other way", by("name", "read_as")["sp500"]["taken"] and not by("name", "read_as")["life"]["taken"] and by("lifelong", "read_as")["life"]["taken"] and not by("lifelong", "read_as")["sp500"]["taken"] and not by("lifelong", "read_as")["gin"]["taken"] and by("group", "read_as")["gamong"]["taken"], by("name", "read_as"))
    for spec_ in ("rank~usp500(close)", "rank~usp500(sma:50)", "rank~usp500(atr:14)", "rank~l(close)", "rank~usp500(high)"):
        said_, why_ = _rule(spec_)
        chk("THE READER REFUSES A RANK BY A PRICE LEVEL, in the set's words: %s" % spec_, not said_ and "price level" in str(why_), (said_, why_))
    for spec_ in ("rank~usp500(sma:50(dollars))", "rank~usp500(ret:21)", "rank~usp500(close~%~sma:50)", "rank~usp500(sum:21(flow))", "rank~usp500(volume)", "rank~usp500($smadist:50)", "rank~l(close~/~sma:50)"):
        chk("...and reads what has no scale: %s" % spec_, _rule(spec_)[0], _rule(spec_))
    import group_facts as GF
    import groups as GP
    import rank as RK
    import selection as SE
    T_ = GP.tag({"g": "sector", "set": "sp500"})
    circle = SE.GROUP_SIGN + "rig"

    def said(f):
        try:
            f()
        except ValueError as e:
            return str(e)
        return None
    chk("THE READER REFUSES WHAT THE SET SAYS IS NOT TAKEN: a circle's rank in a universe and inside a group, in the set's own words", said(lambda: RK.records("rank~usp500(ret:21)", circle)) == by("lifelong", "read_as")["sp500"]["why"] and said(lambda: GF.records("rank" + T_ + "(ret:21)", circle)) == by("lifelong", "read_as")["gin"]["why"])
    chk("...a ranked box is a rank: by a price level refused, by what has no scale read", "price level" in str(said(lambda: GP.check({"g": "basket", "set": "sp500", "line": "sma:50", "res": "1D", "per": 10}))) and said(lambda: GP.check({"g": "basket", "set": "sp500", "line": "ret:21", "res": "1D", "per": 10})) is None)
    chk("THE STAMP MOVES WHEN A SAVED LINE CHANGES, AND ONLY THEN", R["stamp"] == subjects()["stamp"] and len(R["stamp"]) == 16)
    # WHAT IS SAID IS WHAT THE READER DOES: every thing a group takes the language takes, in the same word; every thing it does not, refused in the same words
    ok, bad = True, []
    for kind in GROUPS:
        for sect, spec_of in (("parts", lambda k: k), ("lines", LN.usual), ("machines", _usual)):
            for x in S[kind][sect]:
                if x.get("reads") == "composite":
                    continue
                sp = spec_of(x["key"])
                try:
                    how = RL.group_take(sp)
                    agree = x["taken"] and x["how"] == how
                except ValueError as e:
                    agree = not x["taken"] and x["why"] == str(e)
                if not agree:
                    ok = False
                    bad.append((kind, x["key"]))
    chk("THE SET SAYS WHAT THE READER DOES: each taken in the language's own word, each not taken refused in the same words", ok, bad)
    said_ok = [x for x in S["name"]["machines"] if x.get("rule")]
    chk("...what a rule is said to speak, it speaks", all(_rule(_usual(x["key"]))[0] and RL.family(_usual(x["key"])) == x["family"] for x in said_ok) and by("name", "machines")["boll"]["rule"] is False and by("name", "machines")["boll"]["why_rule"] == NO_WORDS, len(said_ok))
    print("RESULT:", "ALL PASS" if not fails else "FAIL")
    return not fails


if __name__ == "__main__":
    if "--selftest" in sys.argv:
        sys.exit(0 if _selftest() else 1)
    import json
    print(json.dumps(subjects(), indent=1, ensure_ascii=False))
