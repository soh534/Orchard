"""WHAT EACH SUBJECT TAKES (2026-11-04, for every menu: nothing a person can select may be meaningless or undefined for its subject). /vocab?subjects=1 serves, for each kind of
subject a person can read a line of (a name, a group, a sector, a lifelong circle, a universe, a tile of the map or the List), every thing the menus can offer - the parts of a candle, the saved lines, the
machines, what swings read, how a line is read (as is, its rank), the book's lines, what a tile can show - each either taken or not, and for each thing not taken the reason in words. The page builds every menu from this and nothing else. What a
comparison's object may be depends on the line picked, not the kind: that stays the per-line /vocab?s=<spec> and its measures.

WHAT A SUBJECT IS IN THE WORLD: a name is a security with whole candles of its own. A group (a cluster, a basket, a supercluster), a sector and a lifelong circle have one thing of their own, their line: its
close and its open; they have no high or low, and every other number is their members', an amount added up and a rate averaged (rules.group_take, the rule of 2026-11-02). A universe has one line, its breadth.

THE SET IS DERIVED FROM THE READERS, NEVER KEPT BESIDE THEM: `taken`, `how` and `why` are what the language says when it is asked (rules.group_take, the vocabulary's refusals), so the server cannot offer what it
would refuse. Everything the registry and the saved lines hold is here by construction; a machine with no words of its own is named as not offered, so a new one fails the rig until it has them.

  subjects() -> {"stamp": the identity of everything the set says, "kinds": {kind: {"words", "subjects", "parts", "lines", "machines", "swings", "read_as", "book", "comparisons"}}, "grammar": the rule row's own words, "universes", "groupings"}; the tile's kind holds "measures" and "lines"
  of_name(t) -> which universes hold a name: {"sets": {universe: {"taken", "why" when not}}, "groups": {grouping: {"taken", "why" when not}}}: the membership a run reads
  an item: {"key", "words", "taken": bool, "why" when it is not, "how": 'own' | 'line' | 'sum' | 'mean', "reads": 'c' | 'bar' | 'composite' (a machine), "rule": whether a rule can say it, "why_rule" when not, "row": whether a row reading the ticker's group can (a group's own chart draws what its value at a candle cannot yet), "not_yet" and "why_row" when not: the line is defined, the row does not read it so far, "family", "params", "rank": whether its place among its peers means anything, "why_rank" when not}

Run: python subjects.py --selftest"""
import hashlib
import json
import sys

import indicators as I
import lines as LN
import rule_strategy as RS
import rules as RL
import env  # noqa: E402,F401                        # where this process stands: where its starter named it, else a session's own (env.stand_as)

KINDS = {"name": "a name", "group": "a group", "sector": "a sector", "lifelong": "a lifelong circle", "universe": "a universe"}   # what a line is read of
TILE = "tile"                                            # a tile of a set: what the map's two boxes and the List's measure can show
GROUPS = ("group", "sector", "lifelong")                 # the subjects whose one thing of their own is a line
PARTS = {k: I.WORDS[k] for k in RL.CANDLE_PARTS}                       # THE CANDLE'S FACTS (rules.CANDLE_PARTS, their one owner): a rule row reads any of them as a line, and an indicator takes any as its source
PART_PANE = dict(RL.CANDLE_PARTS)                                    # the pane a line of it draws on
MACHINES = {k: I.WORDS[k] for k in ("flow", "adx", "atr", "beta", "boll", "cmf", "cmffine", "streak", "chop", "crsi", "ibs", "ema", "impact", "kama", "macd", "rangepct", "ret", "rsi", "secavg", "secspy", "sma", "std", "spectrum", "align", "subavg", "subsec", "sum", "vwema", "rbeta", "rsec", "rspy", "rsub", "nvwap", "rvwap", "wiggle")}   # the add row's machines, by their words (indicators.WORDS, their one owner)
TITLES = {"ibs": "INTERNAL BAR STRENGTH: where each candle closed in its own range, (close - low) / (high - low) - 0 at its low, 1 at its high",
          "ret": "THE RETURN OVER n CANDLES (the language's ret:n, the treemap's return - its words are the measure's, from the server's one table): the change of its line from n candles back, a share",
          "sum": "THE SUM OVER n CANDLES of a line (the language's sum:n): of the money flow it is NET FLOW (the treemap's net flow), of the dollar volume the window's dollar volume - choose the line in 'on'",
          "against": "A NAME'S LINE AGAINST ITS GROUP: its close over the geometric average of the others of its group (one continuous line through time), its one choice the grouping - each member ÷ the others, read for this one name; a line like any other: every operator takes it as its input, and a rule reads it as the chart draws it",
          "othersof": "THE OTHERS OF ITS GROUP: the geometric average of the names the name's group holds, less itself (one continuous line through time), its one choice the grouping; close ÷ it is the preset close ÷ the others of its group",
          "place": "A MEMBER'S RANK INSIDE ITS GROUP BY A LINE (its input): 1 + the members whose value is larger, equals share the better rank, a member with no value no rank - on a name's chart its rank in its group (its one choice, the grouping), on a group's chart one line per member; a rule reads it from the top or from the bottom",
          "placed": "HOW MANY OF THE GROUP'S MEMBERS ARE RANKED BY A LINE (its input): the count a rank is read against",
          "std": "THE SPREAD OVER n CANDLES (the language's std:n): the standard deviation of its line's last n values - of the one-candle return it is the returns' spread, the vol regime's parts; choose the line in 'on'",
          "flow": "THE CANDLE'S MONEY FLOW, in millions of dollars, signed: its dollar volume times ((close - low) - (high - close)) / (high - low) - an indicator computed from the candle's facts; a sum of it over n candles is net flow",
          "rule": "buy and sell lines built from the indicators on the chart (an event, conditions, AND / OR / NOT), run on the engine (library/rule_strategy.py): every entry and exit on the chart on view",
          "strategy": "one of the rules on the chart, what it trades (a collection) and its money: its book, every name it traded over the period"}   # what a menu's hover says of an item
NOT_OFFERED = set(RL.CANDLE_PARTS) | {                         # the candle's facts: PARTS offers them
               "hull", "wma", "kalman", "lag", "ln", "poly", "effort", "effpct", "fmacd", "frate", "offex"}   # machines a saved line or a measure is built of, never offered by themselves
COMPOSITES = {"each": "each member's", "othersof": "the others of its group", "place": "rank inside its group", "placed": "how many are ranked in its group", "deriv": "derivative", "ratio": "ratio of two indicators", "sweff": "swing efficiency", "swings": "swings (zigzag)", "rspec": "vs spectrum", "rule": "buy / sell rules", "strategy": "buy / sell strategy"}
OTHERS = "othersgeo"                                    # THE OTHERS OF ITS GROUP, before its grouping's tag: the geometric average of the names its group holds less itself (group_facts.GEO), a line of the group read for a name
SPELLINGS = {"each": "each({line})", "othersof": OTHERS, "place": "rank({line})", "placed": "placed({line})", "deriv": "{line}~d", "ratio": "{a}~/~{b}", "sweff": "sweff:{n}", "swings": "swings:{n}", "rspec": "rspec",
             "rule": "rule", "strategy": "strategy"}   # each composite as the language writes it, its open places {named}: the class reads it (rules.klass)
PRESET_WORDS = {"against": "close ÷ the others of its group"}   # A PRESET THE PROGRAM NAMES BESIDE THE SAVED LINES: close over the others of its group, its one choice the grouping (AGAINST)
SWINGS = {"hl": "highs and lows", "cl": "closes", "vw": "VWAP"}
BOOK = {"position:entry": "entry price", "position:sold": "share sold", "position:held": "candles held", "position:value": "its value", "position:names": "names held", "trade:gain": "gain %",
        "group:entry": "entry price", "group:sold": "share sold", "group:held": "candles held", "group:value": "its value", "group:names": "names held"}   # the book's lines: rules.BOOK says what each measures and whose it is
POS_PARTS = ("entry", "sold", "held", "value", "names")          # THE POSITION'S PARTS, in the editor's order
NO_MEMBER_HELD = "this rule reads no member's line: it holds no member - read the position under this chart"
GROUP_NOT_RUN = "the group's names are not run on a name's chart: read this chart's position"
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
GROUPINGS = {"cluster": ("cluster", "clusters"), "basket": ("basket", "baskets"), "sector": ("sector", "sectors"), "super": ("supercluster", "superclusters")}   # a name's groups: the words of groups.GROUPINGS
CHART_KINDS = ("name", "group", "sector", "lifelong")    # what a chart can show: a universe is read by a row, never charted
NO_FUND = {"marketcap": "a fund has no shares", "pe": "a fund has no earnings", "composite": "a fund has no earnings", "leadage": "a fund has no earnings"}   # what a fund does not have: not taken while a set holds funds

NO_HIGH_LOW = RL.NO_HIGH_LOW
NO_VWAP = "the VWAP input reads a security's trades: a group average or an own-moves lens has none"
NO_CANDLE = "a universe has no candle of its own: read its breadth, or a name's place in it"
NO_EACH = I.NO_EACH
AGAINST = "close~/~" + OTHERS                           # A NAME'S LINE AGAINST ITS GROUP, before its grouping's tag (~g<recipe>, groups.tag): the language's own spelling, served so the page writes no copy
PLACE_SPELLING = {"place": "rank", "placed": "placed"}   # the language's own words for a place and for how many hold one (group_facts.PLACES; indicators.MEMBER_PLACES inside each)
OTHERS_NO_GROUP = "a group's own line has no group of its own: on a group's chart each member reads the others as its leaf, each member's the geometric average of the others"
AGAINST_NO_GROUP = "a group's own line has no group of its own: on a group's chart, each member ÷ the others is this line for every member"
EACH_MEMBER = "a line drawn for each member: read it with the subject 'the member', or across its members as the highest or the lowest of them"
ACROSS_NEEDS = "the highest or the lowest among a group's members reads a line drawn for each member: add one to the chart first (each member ÷ the others, or a line made of it)"
EACH_NO_TILE = "each member's line is a line for every member of a group: a tile shows one number per name"
NO_UNIVERSE_LINE = "a universe has one line of its own, its breadth: read a name's rank in it instead"
NOT_A_NAME = "a name is no lifelong circle: this reads the lifelong clusters a strategy trades"
NOT_A_MEMBER = "a %s is no member of a universe: read its rank among its own kind"
ACROSS = [{"key": k, "words": "the %s among its members" % k, "taken": True, "across": True} for k in I.EXTREMES]   # A GROUP READS A LINE DRAWN FOR EACH MEMBER ACROSS ITS MEMBERS (group_facts.extreme_among): the highest or the lowest of the members' values at a close - two entries of a group subject's read-as, the spelling the language's own (indicators.EXTREMES)
MEMBER_RANK = {"key": "member", "words": "its rank inside", "taken": True}   # a member's line read as its rank inside the group on view (each(rank(L))): the page names the group
NO_WORDS = "it has no words a rule can use"
NO_TICKER = "this chart has no ticker"
NO_MEMBERS = "this chart has no members"
CUBE_SAYS = {"laying": "its cube is being laid: read name by name until it stands",
             "would lay": "no cube yet: read name by name, and the world lays one of %(needs).1f GB",
             "does not fit": "no cube and no room for one (%(needs).1f GB, %(free).1f free, %(reserve).0f kept): read name by name"}
NOT_YET_UNIVERSE = "a row cannot yet read a machine over a universe's breadth"
NO_POSITION_YET = "a line that enters holds no position yet: this is a leaving line's"
NO_MOMENTS = "it has no moments"
GRAMMAR = {"row": {"candle": "candle", "position": "the position", "trade": "the last trade", "delay": "the moment's delay", "delay_why": "only beside a swing moment", "gline": "its line", "breadth": "breadth above own SMA n", "no_moments": NO_MOMENTS, "each_member": EACH_MEMBER, "across_needs": ACROSS_NEEDS, "how": {"sum": "its members' sum", "mean": "its members' mean"}},   # what a row reads besides a line: each its words
           "reads": [{"key": "at", "words": "offset", "taken": True}, {"key": "entry", "words": "at entry", "taken": True, "line": "leave", "why_enter": NO_POSITION_YET}, {"key": "highest", "words": "highest of", "taken": True}, {"key": "lowest", "words": "lowest of", "taken": True}],   # where a side reads its line
           "over": [{"key": "last", "words": "the last", "taken": True}, {"key": "since", "words": "since entry", "taken": True, "line": "leave", "why_enter": NO_POSITION_YET}],   # the stretch a highest or a lowest is of
           "delay": [{"key": "<=", "words": "at most", "taken": True}, {"key": ">=", "words": "at least", "taken": True}],   # the moment's delay
           "acts": {side: [{"key": act + ("-share" if share else ""), "words": RL.ACT_WORDS[(side, act, share)], "taken": True, "act": act, "said": RL.SHARE_WORDS[side] % "{pct}" if share else RL.ACT_WORDS[(side, act, share)], "line": dict({"act": act} if act != RL.ACTS[side][0] else {}, **({"part": None} if share else {}))}
                          for act in RL.ACTS[side] for share in ((False, True) if act == "leave" else (False,))] for side in ("buy", "sell")},   # A LINE'S ACT, each side's menu from the one table (rules.ACT_WORDS), its side's first act first: the fields the line is written with ("part": None - the share's number to type)
           "objects": [{"key": "num", "words": "a number", "taken": True}, {"key": "candle", "words": "candle", "taken": True}, {"key": "position", "words": "the position's entry price", "taken": True}, {"key": "pvalue", "words": "the position's value", "taken": True}]}   # what a word can be compared with, besides a line on the chart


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
    """How this subject takes the line: (True, how, None) or (False, None, the words). Each of a line written for one name is a group's: a
    line for every member, drawn on its chart ('each'); a name has no members."""
    if I.is_each(spec) and kind not in GROUPS:
        return False, None, NO_EACH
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


def _row_tag():
    """A grouping, to ask the reader what a group's row reads: what a group takes is the line's, whichever group (rule_strategy.group_word)."""
    import groups as GP
    return GP.tag({"g": "sector", "set": "sp500"})


def _spelling(name):
    """A registry word as the language writes it with every number open: 'sma:{1}', 'ibs'."""
    ps = I.PARAMS.get(name, [])
    return name + (":" + ",".join("{%d}" % i for i in range(1, len(ps) + 1)) if ps else "")


def _item(kind, key, words, spec, params=None, spelling=None):
    """One thing a menu can offer, as this subject takes it, and what it is (rules.klass of its spelling: a fact, an indicator or a preset)."""
    ok, how, why = _taken(kind, spec)
    out = {"key": key, "words": words, "taken": ok, "class": RL.klass(spelling or spec)}
    if params is not None:
        out["params"] = params
    if not ok:
        out["why"] = why
        return out
    out["how"] = how
    if how == "each":                                    # a line drawn for each member: a rule reads it for the member (the subject 'the member')
        said, why_rule = _rule(spec)
        out["rule"] = said
        if said:
            out["family"] = RL.family(spec)
        else:
            out["why_rule"] = why_rule
        return out
    said, why_rule = _rule(spec)
    out["rule"] = said
    if said:
        out["family"] = RL.family(spec)
    else:
        out["why_rule"] = why_rule
    if said and kind in ("group", "sector"):                 # a row reading the ticker's group, not the group's own chart: its value at the candle, one number
        v = RS.vocabulary(RS.group_word(spec)["form"].replace("{T}", _row_tag()) + "~s/1D", "T")
        out["row"] = v is not None and "refused" not in v
        if not out["row"]:                                   # a line the group takes and a rule can say is defined: a row that cannot read it is a gap, not a meaning
            out["not_yet"] = True
            out["why_row"] = "not yet: " + (NO_WORDS if v is None else v["refused"])
    if said or how in ("sum", "mean", "line"):
        no = RL.rank_refusal(spec)
        out["rank"] = no is None
        if no:
            out["why_rank"] = no
    return out


def _parts(kind):
    if kind == "universe":
        return [{"key": k, "words": w, "taken": False, "why": NO_CANDLE, "pane": PART_PANE[k], "class": RL.klass(k)} for k, w in PARTS.items()]
    return [dict(_item(kind, k, w, k), pane=PART_PANE[k]) for k, w in PARTS.items()]


def _cube_says(state):
    """What a click at a size does on a universe or a group, from the fact (world.cube_states), its numbers the disk's own: a lay is promised only where one would start."""
    return CUBE_SAYS[state["state"]] % {k: state.get(k, 0) / 1e9 for k in ("needs", "free", "reserve")}


def _sizes(kind, states):
    """THE CANDLE SIZES THIS SUBJECT CAN BE READ AT (2026-11-04: from what the world holds, never a list), 'as the chart' first, the largest next. A name is read from its own candles; a universe and a group from the universes' cube, and a size with no cube has one meaning all the same: it is offered, and says what the click does."""
    import exchange_time as XT
    ordered = list(reversed(list(states)))
    cost = {} if kind == "name" else {z: _cube_says(s) for z, s in states.items() if s["state"] != "held"}
    return [{"key": "", "words": "as the chart", "taken": True}] + [dict({"key": z, "words": XT.words(z), "taken": True}, **({"says": cost[z]} if z in cost else {})) for z in ordered]


def _lines(kind):
    out = []
    for k, r in LN.table().items():
        if kind == "universe":
            out.append({"key": k, "words": r["words"], "taken": False, "why": NO_UNIVERSE_LINE, "class": RL.klass(r["spec"])})
        else:
            out.append(_item(kind, k, r["words"], LN.usual(k), spelling=r["spec"]))
    return out


def _machines(kind):
    """Every machine the add row offers, then what is built of other lines or runs over the subject's own candles (their sides are lines the row already offers). A universe is read by a row of a rule, never
    charted: what a chart adds is not for it."""
    out = [dict(_item(kind, k, w, _usual(k), [list(p) for p in I.PARAMS.get(k, [])], _spelling(k)), reads=I.REGISTRY[k][1], **({"not_yet": NOT_YET_UNIVERSE} if kind == "universe" else {}), **({"title": TITLES[k]} if k in TITLES else {})) for k, w in MACHINES.items()]
    no_own = {"rspec": "%s compares one security with its spectrum: a group is no security" % COMPOSITES["rspec"], "against": AGAINST_NO_GROUP, "othersof": OTHERS_NO_GROUP} if kind in GROUPS else {"each": NO_EACH}
    if kind == "universe":
        no_own = {k: "a universe is read by a rule's row, never charted: read its breadth" for k in COMPOSITES}
    own = {"against": {"spec": AGAINST, "groupings": list(GROUPINGS)}, "othersof": {"spec": OTHERS, "groupings": list(GROUPINGS)}}   # its one choice, the grouping: the groupings a name's group is read in, and the spelling the grouping's tag follows
    if kind == "name":                                   # A PLACE ON A NAME'S CHART: its one choice too, the grouping its group is read in (rank~g<grouping>(line)); on a group's chart the group on view (each(rank(line)))
        own.update({k: {"spec": PLACE_SPELLING[k], "groupings": list(GROUPINGS)} for k in PLACE_SPELLING})
    else:
        own.update({k: {"spec": PLACE_SPELLING[k]} for k in PLACE_SPELLING})
    words = dict(COMPOSITES, **PRESET_WORDS)
    spelt = dict(SPELLINGS, against=AGAINST)
    if kind == "universe":
        no_own.update({k: "a universe is read by a rule's row, never charted: read its breadth" for k in PRESET_WORDS})
    return out + [dict({"key": k, "words": w, "reads": "composite", "taken": k not in no_own, "class": RL.klass(spelt[k])}, **({"why": no_own[k]} if k in no_own else {}), **({"title": TITLES[k]} if k in TITLES else {}), **own.get(k, {})) for k, w in words.items()]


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
    inside = lambda why: [dict({"key": "gin:" + g, "words": "its rank inside its " + w[0], "taken": why is None}, **({} if why is None else {"why": why})) for g, w in GROUPINGS.items()]
    if kind == "name":
        return [as_is] + uni(True) + inside(None) + [{"key": "life", "words": "its rank among the lifelong clusters", "taken": False, "why": NOT_A_NAME}]
    if kind == "lifelong":
        return [as_is] + uni(False) + inside(RL.CIRCLE_NOT_IN_GROUP) + [{"key": "life", "words": "its rank among the lifelong clusters", "taken": True}] + [dict(x) for x in ACROSS]
    if kind in GROUPS:
        return [as_is] + uni(False) + [{"key": "gamong", "words": "its rank among its kind", "taken": True}] + [dict(x) for x in ACROSS]
    return [as_is]


def _position(family, why=None):
    """The position's parts a row of this subject reads, each with its spelling (rules.BOOK) - `family` 'position' (one leg: the chart's
    own, or the member's) or 'group' (all a rule of the member holds of the group); taken, or greyed in the words rules.check refuses it
    with (rules.GROUP_LEG), or in `why` for every part (a subject whose position this rule cannot hold)."""
    out = []
    for p in POS_PARTS:
        spec = family + ":" + p
        no = why or RL.GROUP_LEG.get(spec)
        out.append(dict({"key": p, "words": BOOK[spec], "spec": spec, "taken": no is None, "line": RL.BOOK[spec][1]}, **({"why": no} if no else {})))
    return out


def _subject_menu(kind):
    """What a row's subject can be on a chart of this kind: the chart's own, a universe, the ticker's groups (a security the page adds: the ones it has at hand). A chart of no ticker has no ticker's group.
    A SUBJECT'S POSITION IS SAID AND TRUE: each subject a rule can hold says the position's parts it reads, as the rule holds it - `own`
    where the rule holds this chart itself (one instrument), `of_member` where it is a rule of the member (a leg of each member)."""
    import dataset_query as dq
    if kind not in CHART_KINDS:
        return []
    member = [dict({"key": "member", "words": "the member", "taken": kind in GROUPS, "read_as": [{"key": "", "words": "as is", "taken": True}, MEMBER_RANK],
                    "position": {"own": _position("position", NO_MEMBER_HELD if kind in GROUPS else NO_MEMBERS), "of_member": _position("position", None if kind in GROUPS else NO_MEMBERS)}}, **({} if kind in GROUPS else {"why": NO_MEMBERS}))]   # THE MEMBER: served on every chart, taken on a group's chart (a row reads a line drawn for each member (each), for the member - the rule run for each one; how it reads one is its own: as is, or its rank inside the group on view (the page names the group); its position the member's own leg), greyed on any other with its reason (a name's chart has no members)
    chart = {"own": _position("position"), "of_member": _position("group") if kind in GROUPS else _position("position")}   # this chart's: its own position; on a group's chart, in a rule of the member, all it holds of the group together
    import basket_strategy as _bs
    this = dict({"key": "", "words": "the chart on view", "taken": True, "position": chart}, **({"line": _bs.LINE} if kind in GROUPS else {}))   # on a group's chart, its own line's key: a rule of the member reads the cluster's candle spelled with it (a bare part is the member's)
    return [this] + member + [{"key": "uni:" + u, "words": t, "taken": True} for u, t in dq.UNIVERSE_WORDS.items()] + [
        dict({"key": "grp:" + g, "words": "ticker's " + w[0], "taken": kind == "name"}, **({} if kind == "name" else {"why": NO_TICKER}), **({"position": {"own": _position("position", GROUP_NOT_RUN), "of_member": _position("position", GROUP_NOT_RUN)}} if kind == "name" else {})) for g, w in GROUPINGS.items()]


_EVER = {}                                               # (the world's version, a universe) -> the ids it ever held


def _ever_held(ds, u):
    """The names a universe ever held: members_of's own answer, once for a world."""
    import dataset_query as dq
    import world as W
    key = (ds.get("mtime"), u)
    if key not in _EVER:
        on = W.members_of(ds, u, dq.FLOOR).any(axis=1)
        _EVER[key] = {m["t"] for m, k in zip(ds["recs"], on) if k}
    return _EVER[key]


def of_name(t):
    """WHICH SETS HOLD A NAME (2026-11-04, row 2: 'ticker's sector' on QQQ ran, 0 trades, no word): a group of a set is read from the set's members (groups.table: no member, no group at any candle), so a name no universe holds has no cluster, no basket, no sector and no supercluster, and a set that does not hold it has no group of it. The membership a run reads, said before the run."""
    import dataset_query as dq
    ds = dq._load()
    m = ds["by_t"].get(t)
    word = dq.ticker_now(m) if m else str(t).split("@")[0]
    held = {u: t in _ever_held(ds, u) for u in dq.UNIVERSE_WORDS}
    sets = {u: dict({"taken": held[u]}, **({} if held[u] else {"why": "%s is no member of %s" % (word, w)})) for u, w in dq.UNIVERSE_WORDS.items()}
    groups = {g: dict({"taken": any(held.values())}, **({} if any(held.values()) else {"why": "%s has no %s" % (word, w[0])})) for g, w in GROUPINGS.items()}
    return {"sets": sets, "groups": groups}


def _comparisons():
    """The language's words, each family's (rules.WORDS): the moment it ... and while it ..., each with the object it takes."""
    return {f: {"when": [[w, t, o] for w, (t, o) in d["when"].items()], "while": [[w, t, o] for w, (t, o) in d["while"].items()]} for f, d in RL.WORDS.items()}


def _tile():
    """What a tile can show: the map's measures (some the language's saved lines, some the world's own facts), each with how it reads, and the saved lines. A fund has no shares or earnings: `no_fund` is why, while a set holds funds."""
    import derivations as D
    ms = [dict({"key": k, "words": MACHINES[I.spec_name(D.MEASURE_LINES[k].replace("{n}", "1"))] if k in D.MEASURE_LINES else w, "taken": True}, **f, **({"no_fund": NO_FUND[k]} if k in NO_FUND else {}), **({"line": D.MEASURE_LINES[k]} if k in D.MEASURE_LINES else {})) for k, (w, f) in TILE_MEASURES.items()]   # a measure that is an indicator itself says its spelling: a ranked basket reads it as a line
    return {"words": "a tile", "measures": ms, "lines": [dict({"key": k, "words": r["words"], "taken": not I.is_each(LN.usual(k))}, **({"why": EACH_NO_TILE} if I.is_each(LN.usual(k)) else {})) for k in LN.table() for r in (LN.table()[k],)]}


def subjects():
    """Every kind of subject, each with the whole set it takes, and a stamp that is the identity of everything the set says."""
    words = _comparisons()
    import dataset_query as dq
    import execution as EX
    import mix as MX
    import world as W
    states = W.cube_states()
    kinds = {k: {"words": w, "subjects": _subject_menu(k), "sizes": _sizes(k, states), "parts": _parts(k), "lines": _lines(k), "machines": _machines(k), "swings": _swings(k), "read_as": _read_as(k), "book": _book() if k != "universe" else [], "comparisons": words} for k, w in KINDS.items()}
    kinds[TILE] = _tile()
    import exchange_time as XT
    grammar = dict(GRAMMAR, money=[{"key": "slots", "words": "a fixed slot each", "taken": True}, {"key": "board", "words": "the money by height", "taken": True, "usual": {"n": 50, "size": XT.size_named(1, "day"), "d": 0.10, "reset": XT.size_named(1, "month")}}], execs=[dict({"key": k, "words": EX.LINE_WORDS[k], "taken": True}, **({"needs_level": EX.NO_LEVEL} if k == "resting" else {})) for k in EX.ENTRIES],
                   mix_kinds=[{"key": "sleeves", "words": "saved strategies, each with its own money", "taken": True}, {"key": "pairs", "words": "every pair of a set, each pair one account", "taken": True}],
                   pair_forms=[{"key": k, "words": w, "taken": True} for k, w in MX.PAIR_FORMS.items()], pair_sets=[{"key": u, "words": t, "taken": True, "says": MX.pairs_said({"kind": u})} for u, t in dq.UNIVERSE_WORDS.items()] + [{"key": "list", "words": "a list ...", "taken": True}],
                   trades=[{"key": u, "words": t, "taken": True} for u, t in dq.UNIVERSE_WORDS.items()] + [{"key": "lineages", "words": "the lifelong clusters", "taken": True}, {"key": "list", "words": "a list ...", "taken": True}],
                   member_trades=RL.MEMBER_OVER_COLLECTION)   # what a strategy trades: a collection, never one chart; a rule of the member over one is refused (rules._check)
    said = {"kinds": kinds, "grammar": grammar, "universes": [{"key": u, "words": t, "taken": True} for u, t in dq.UNIVERSE_WORDS.items()], "groupings": {g: list(w) for g, w in GROUPINGS.items()},
            "sector_funds": [{"key": dq.holder_of(t), "shown": t, "words": w} for t, w in dq.SECTOR_FUNDS.items()]}
    return dict(said, stamp=hashlib.blake2b(json.dumps(said, sort_keys=True).encode(), digest_size=8).hexdigest())   # THE STAMP IS THE IDENTITY OF ALL THE SET SAYS: two sets that say different things (a saved line, a size's cost words with the disk's numbers) never share one


def _selftest():
    import dataset_query as DQ
    import execution as EX
    import world as WD
    GP_WORDS, EX_ENTRIES, DQ_WORDS = GROUPINGS, EX.ENTRIES, DQ.UNIVERSE_WORDS
    import mix as MX_
    was_held, was_states, was_said, was_holder = WD.sizes_held, WD.cube_states, MX_.pairs_said, DQ.holder_of
    WD.sizes_held = lambda: {"name": ["1m", "15m", "2h", "1D", "1W"], "cube": ["1D", "1W"], "laying": ["15m"]}   # a world of known sizes: the gate runs this with none
    WD.cube_states = lambda: dict(zip(WD.sizes_held()["name"], ({"state": "does not fit", "needs": 708.2e9, "free": 419.9e9, "reserve": 100e9, "fits": False}, {"state": "laying"}, {"state": "would lay", "needs": 6.4e9, "free": 419.9e9, "reserve": 100e9, "fits": True}, {"state": "held"}, {"state": "held"})))
    DQ.holder_of = lambda t, ds=None: t + "@1"
    MX_.pairs_said = lambda u: "the cost of " + u["kind"]   # as is what a set holds
    try:
        return _rig(DQ, WD, GP_WORDS, EX_ENTRIES, DQ_WORDS)
    finally:
        WD.sizes_held, WD.cube_states, MX_.pairs_said, DQ.holder_of = was_held, was_states, was_said, was_holder


def _rig(DQ, WD, GP_WORDS, EX_ENTRIES, DQ_WORDS):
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
        set(by(k, "parts")) == set(RL.CANDLE_PARTS) and set(by(k, "lines")) == set(LN.table()) and set(by(k, "machines")) == set(MACHINES) | set(COMPOSITES) | set(PRESET_WORDS) for k in KINDS))
    cls = {(sect, x["key"]): x["class"] for k in KINDS for sect in ("parts", "lines", "machines") for x in S[k][sect]}
    regs = {key for (sect, key) in cls if sect == "machines" and key not in PRESET_WORDS}
    chk("A MENU ENTRY IS A FACT, AN INDICATOR OR A PRESET, AND THE VOCABULARY SAYS WHICH (rules.klass of its spelling, the same for every kind): the candle's facts are the six; every registry word is one head with nothing chosen; "
        "every saved line and every preset the program names has something chosen; nothing is in both",
        {key for (sect, key), c in cls.items() if c == "fact"} == set(RL.CANDLE_PARTS) == {key for (sect, key) in cls if sect == "parts"}
        and all(cls[("machines", key)] == "indicator" for key in regs) and all(c == "preset" for (sect, key), c in cls.items() if sect == "lines" or key in PRESET_WORDS)
        and not ({key for (sect, key) in cls if sect == "lines"} & (regs | set(RL.CANDLE_PARTS))) and len({(sect, key, c) for k in KINDS for sect in ("parts", "lines", "machines") for x in S[k][sect] for (key, c) in ((x["key"], x["class"]),)}) == len(cls),
        sorted((sect, key, c) for (sect, key), c in cls.items() if (sect == "machines" and key in regs and c != "indicator") or ((sect == "lines" or key in PRESET_WORDS) and c != "preset") or (sect == "parts" and c != "fact")))
    chk("...the class is what the spelling says: a head with its numbers and its input open an indicator; a number fixed, an input filled, two heads, a saved line named, a grouping written a preset",
        [RL.klass(s_) for s_ in ("close", "dollars", "flow", "sma:{n}", "each({line})", "{a}~/~{b}", "{line}~d", "sma:{n}(dollars)", "sma:20", "ret:231(lag:21)", "close~%~sma:{n}", "$netflow:{n}", "close~/~othersgeo")]
        == ["fact", "fact", "indicator", "indicator", "indicator", "indicator", "indicator", "preset", "preset", "preset", "preset", "preset", "preset"]
        and by("name", "machines")["std"]["class"] == "indicator" and by("name", "machines")["std"]["taken"] and RL.klass(_spelling("std")) == "indicator")
    chk("...the book's lines are the language's, each saying whose it is; a universe has no book", set(BOOK) == set(RL.BOOK) and by("name", "book")["position:entry"]["line"] == "leave" and by("name", "book")["trade:gain"]["line"] == "any" and S["universe"]["book"] == [], by("name", "book"))
    chk("...a tile's kind says what the map can show, with a fund's reasons", by(TILE, "measures")["netflow"]["signed"] is True and by(TILE, "measures")["pe"]["no_fund"] and set(by(TILE, "lines")) == set(LN.table()), S[TILE]["measures"][:2])
    chk("...every machine of the registry is offered with its words or named as not offered: a new one fails here until it has them", set(I.REGISTRY) <= set(MACHINES) | NOT_OFFERED, sorted(set(I.REGISTRY) - set(MACHINES) - NOT_OFFERED))
    chk("...every part of a candle has its words", set(PARTS) == set(RL.CANDLE_PARTS), sorted(set(PARTS) ^ set(RL.CANDLE_PARTS)))
    chk("NOTHING IS LEFT UNDEFINED: each thing is taken, or not with its reason in words; each has its words", all(x["words"] and (x["taken"] or x.get("why")) for _k, _s, x in every), [(k, s, x["key"]) for k, s, x in every if not (x["words"] and (x["taken"] or x.get("why")))])
    chk("...every machine and saved line at its usual numbers can be asked: none raises", all("why" not in x or "list index" not in x["why"] for _k, _s, x in every))
    n = by("name", "parts")
    chk("A NAME TAKES EVERY PART OF ITS CANDLE, ITS OWN", all(n[p]["taken"] and n[p]["how"] == "own" for p in PARTS), n)
    for kind in GROUPS:
        g = by(kind, "parts")
        chk("%s: ITS CLOSE AND ITS OPEN ARE ITS OWN LINE'S; IT HAS NO HIGH OR LOW; ITS VOLUME AND DOLLARS ARE ITS MEMBERS', ADDED UP" % KINDS[kind].upper(),
            g["close"]["how"] == "line" and g["open"]["how"] == "line" and not g["high"]["taken"] and not g["low"]["taken"] and g["high"]["why"] == NO_HIGH_LOW == g["low"]["why"] and all(g[p]["how"] == "sum" for p in ("volume", "dollars")), g)
        m = by(kind, "machines")
        chk("...an average of the line is the line's; the money flow, an indicator, its members' added up; a rate is its members' mean; an average of each member's own price and the ATR are not taken, each saying why",
            m["sma"]["how"] == "line" and m["ibs"]["how"] == "mean" and by(kind, "lines")["dollarvol"]["how"] == "sum" and m["flow"]["how"] == "sum" and "flow" not in g and not m["vwema"]["taken"] and "own price" in m["vwema"]["why"] and not m["atr"]["taken"] and "price" in m["atr"]["why"], {k: m[k] for k in ("sma", "ibs", "vwema", "atr")})
        ln = by(kind, "lines")
        chk("...the saved lines as the rule says: net flow and the average dollar volume added up, CMF averaged, a return the line's own", ln["netflow"]["how"] == "sum" and m["cmf"]["how"] == "mean" and m["ret"]["how"] == "line" and ln["dollarvol"]["how"] == "sum", ln)
        sw = by(kind, "swings")
        chk("...swings read its closes alone", sw["cl"]["taken"] and not sw["hl"]["taken"] and not sw["vw"]["taken"], sw)
        chk("...A RANK READS WHAT HAS NO SCALE: its close and an SMA of it are no place among its kind; net flow, a return, a distance to an average are", g["close"]["rank"] is False and "price level" in g["close"]["why_rank"] and m["sma"]["rank"] is False and ln["netflow"]["rank"] is True and m["ret"]["rank"] is True and ln["smadist"]["rank"] is True, (g["close"], ln["netflow"], m["ret"]))
    u = S["universe"]
    chk("A UNIVERSE HAS ITS BREADTH: no candle, no saved line; a machine that reads one series can run over its line, one that reads whole candles says why",
        all(not x["taken"] for x in u["parts"] + u["lines"] + u["swings"]) and by("universe", "machines")["sma"]["taken"] and not by("universe", "machines")["ibs"]["taken"] and "whole candles" in by("universe", "machines")["ibs"]["why"] and not by("universe", "machines")["rule"]["taken"], u["parts"])
    chk("READ AS: a name's rank in a universe, a circle's among the circles and nothing else, never the other way", by("name", "read_as")["sp500"]["taken"] and not by("name", "read_as")["life"]["taken"] and by("lifelong", "read_as")["life"]["taken"] and not by("lifelong", "read_as")["sp500"]["taken"] and not by("lifelong", "read_as")["gin:sector"]["taken"] and by("group", "read_as")["gamong"]["taken"], by("name", "read_as"))
    chk("A GROUP READS A LINE DRAWN FOR EACH MEMBER ACROSS ITS MEMBERS: 'the highest among its members' and 'the lowest among its members' are two entries of the read-as of a group, a sector and a lifelong circle, from the language's own words (indicators.EXTREMES), and of no name's, no tile's and no universe's (no members there); the same two spellings are what a row reads (rule_strategy.vocabulary accepts highest(each(L)) and lowest(each(L)))",
        all([x["key"] for x in S[k_]["read_as"] if x["key"] in I.EXTREMES] == list(I.EXTREMES) for k_ in GROUPS) and all(not any(x["key"] in I.EXTREMES for x in S[k_].get("read_as", [])) for k_ in S if k_ not in GROUPS)
        and all([x["key"] for x in S[k_]["read_as"] if x.get("across")] == list(I.EXTREMES) for k_ in GROUPS) and all((x.get("across") is True) == (x["key"] in I.EXTREMES) for k_ in S for x in S[k_].get("read_as", [])) and not any(x.get("across") for k_ in GROUPS for x in by(k_, "subjects")["member"]["read_as"])
        and by("group", "read_as")["highest"]["words"] == "the highest among its members" and by("lifelong", "read_as")["lowest"]["words"] == "the lowest among its members"
        and all(RS.vocabulary(k_ + "(each(ret:21(close)))").get("family") == "line" for k_ in I.EXTREMES), [(k_, [x["key"] for x in S[k_].get("read_as", [])]) for k_ in S])
    chk("...a rank inside a group is one item per kind of group, in that kind's word", {x["key"] for x in S["name"]["read_as"] if x["key"].startswith("gin:")} == {"gin:" + g for g in GP_WORDS} and by("name", "read_as")["gin:super"]["words"] == "its rank inside its supercluster", S["name"]["read_as"])
    chk("A SIZE IS OFFERED BY WHAT THE WORLD HOLDS: every kind the same sizes, 'as the chart' first, the largest next; a size with no cube says what the click does on a universe and a group, and nothing on a name", [x["key"] for x in S["name"]["sizes"]] == ["", "1W", "1D", "2h", "15m", "1m"] and all([x["key"] for x in S[k]["sizes"]] == [x["key"] for x in S["name"]["sizes"]] for k in KINDS) and all(x["taken"] for k in KINDS for x in S[k]["sizes"]) and not any("says" in x for x in S["name"]["sizes"]), S["group"]["sizes"])
    states = WD.cube_states()
    said = {c: [x.get("says") for x in S["group"]["sizes"] if x["key"] and states[x["key"]]["state"] == c] for c in ("held", "laying", "would lay", "does not fit")}
    chk("WHAT A SIZE SAYS IS WHAT A CLICK WOULD DO, by the world's own fact: a cube held says nothing, one being laid says so, a lay that would start its bytes, and one that would not never promises it, with the disk's numbers", not any(said["held"]) and "being laid" in said["laying"][0] and "lays one of 6.4 GB" in said["would lay"][0] and "lays" not in said["does not fit"][0] and "no room" in said["does not fit"][0] and all(n in said["does not fit"][0] for n in ("708.2", "419.9", "100")), said)
    chk("...A GAP IS A GAP: a machine over a universe's breadth has a meaning a row cannot yet read: not_yet, never a refusal of its meaning", all(x.get("not_yet") == NOT_YET_UNIVERSE for x in S["universe"]["machines"] if x["taken"] and x.get("reads") != "composite"), S["universe"]["machines"][:2])
    chk("A ROW'S SUBJECT: on a name's chart the ticker's groups are taken; on a chart of no ticker each is greyed, 'this chart has no ticker'; a universe is no chart", all(by("name", "subjects")["grp:" + g]["taken"] for g in GP_WORDS) and all(not by(k, "subjects")["grp:" + g]["taken"] and by(k, "subjects")["grp:" + g]["why"] == NO_TICKER for k in GROUPS for g in GP_WORDS) and S["universe"]["subjects"] == [] and all(by(k, "subjects")[""]["taken"] for k in CHART_KINDS), S["group"]["subjects"])
    acts_ = R["grammar"]["acts"]
    chk("A LINE'S ACT, ONE MENU A SIDE FROM ONE TABLE: a buy line buys / buys back all that is short / buys back a share of what is short; a sell line sells all that remains / sells a share of what is held / sells short - "
        "each its words the language's own (rules.ACT_WORDS) and the fields its line is written with: the side's first act nothing, the other its act, a share its number to type",
        [x["words"] for x in acts_["buy"]] == ["buys", "buys back all that is short", "buys back a share of what is short"]
        and [x["words"] for x in acts_["sell"]] == ["sells all that remains", "sells a share of what is held", "sells short"]
        and [x["line"] for x in acts_["buy"]] == [{}, {"act": "leave"}, {"act": "leave", "part": None}] and [x["line"] for x in acts_["sell"]] == [{}, {"part": None}, {"act": "enter"}]
        and all(x["words"] == RL.act_words(s_, x["line"]) for s_ in ("buy", "sell") for x in acts_[s_]) and [x["said"] for x in acts_["buy"]] == ["buys", "buys back all that is short", "buys back {pct} of what is short"] and [x["said"] for x in acts_["sell"]][1] == "sells {pct} of what is held" and [x["act"] for x in acts_["buy"]] == ["enter", "leave", "leave"] and [x["act"] for x in acts_["sell"]] == ["leave", "leave", "enter"] and [x["key"] for x in acts_["buy"]] == ["enter", "leave", "leave-share"] and [x["key"] for x in acts_["sell"]] == ["leave", "leave-share", "enter"] and "shares" not in R["grammar"], acts_)
    chk("THE RULE ROW'S OWN WORDS ARE SERVED: where a side reads, the stretch, the delay, a share, the objects, each execution; what only a leaving line has says so", {x["key"] for x in R["grammar"]["reads"]} == {"at", "entry", "highest", "lowest"} and [x for x in R["grammar"]["reads"] if x["key"] == "entry"][0]["why_enter"] == NO_POSITION_YET and {x["key"] for x in R["grammar"]["execs"]} == set(EX_ENTRIES) and [x for x in R["grammar"]["execs"] if x["key"] == "resting"][0]["needs_level"], R["grammar"])
    chk("...every universe is named once, in the universes' words; every grouping its one word and its plural", {x["key"] for x in R["universes"]} == set(DQ_WORDS) and R["groupings"]["super"] == ["supercluster", "superclusters"], R["universes"])
    was_load = DQ._load
    was_members = WD.members_of
    try:
        ds_ = {"mtime": "a rig", "by_t": {"A@1": {"t": "A@1"}, "Q@1": {"t": "Q@1"}, "W@1": {"t": "W@1"}}, "recs": [{"t": "A@1"}, {"t": "Q@1"}, {"t": "W@1"}]}
        DQ._load = lambda: ds_
        WD.members_of = lambda ds, u, floor: __import__("numpy").array([[True], [False], [u == "world"]])
        A_, Q_, W_ = of_name("A@1"), of_name("Q@1"), of_name("W@1")
        chk("A NAME'S GROUPS ARE THE MEMBERSHIP A RUN READS: a name a universe holds has its groups there; a name no universe holds has none, each saying so; a name one universe holds has that set alone",
            A_["groups"]["sector"]["taken"] and all(A_["sets"][u]["taken"] for u in DQ_WORDS) and not Q_["groups"]["sector"]["taken"] and Q_["groups"]["sector"]["why"].endswith("has no sector") and not any(Q_["sets"][u]["taken"] for u in DQ_WORDS)
            and W_["groups"]["sector"]["taken"] and W_["sets"]["world"]["taken"] and not W_["sets"]["sp500"]["taken"] and "no member of" in W_["sets"]["sp500"]["why"], (A_, Q_, W_))
    finally:
        DQ._load = was_load
        WD.members_of = was_members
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
    chk("THE READER REFUSES WHAT THE SET SAYS IS NOT TAKEN: a circle's rank in a universe and inside a group, in the set's own words", said(lambda: RK.records("rank~usp500(ret:21)", circle)) == by("lifelong", "read_as")["sp500"]["why"] and said(lambda: GF.records("rank" + T_ + "(ret:21)", circle)) == by("lifelong", "read_as")["gin:sector"]["why"])
    chk("...a ranked box is a rank: by a price level refused, by what has no scale read", "price level" in str(said(lambda: GP.check({"g": "basket", "set": "sp500", "line": "sma:50", "res": "1D", "per": 10}))) and said(lambda: GP.check({"g": "basket", "set": "sp500", "line": "ret:21", "res": "1D", "per": 10})) is None)
    was_cs = WD.cube_states
    try:
        WD.cube_states = lambda: {k: dict(v, free=v["free"] - 0.1e9) if "free" in v else v for k, v in was_cs().items()}   # the disk's free space 0.1 GB less, every saved line as it was
        moved = subjects()
    finally:
        WD.cube_states = was_cs
    chk("THE STAMP IS THE IDENTITY OF ALL THE SET SAYS: the same set, the same stamp; a size's cost words changed under the same saved lines, another stamp",
        R["stamp"] == subjects()["stamp"] and len(R["stamp"]) == 16 and moved["kinds"] != R["kinds"] and moved["stamp"] != R["stamp"], (R["stamp"], moved["stamp"]))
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
    each_keys = [k for k in LN.table() if I.is_each(LN.usual(k))]
    chk("EACH MEMBER'S LINES ARE A GROUP'S: each member \u00f7 the others and the lines made of it taken by a group, a sector and a lifelong circle as 'each', a rule's for the member in a line's words; a name and a tile greyed in their words",
        each_keys == ["others"] and by("group", "machines")["each"]["taken"] and by("name", "machines")["each"]["why"] == NO_EACH and all(by(k_, "lines")[x_]["taken"] and by(k_, "lines")[x_]["how"] == "each" and by(k_, "lines")[x_]["rule"] is True and by(k_, "lines")[x_]["family"] == "line" for k_ in GROUPS for x_ in each_keys)
        and all(not by("name", "lines")[x_]["taken"] and by("name", "lines")[x_]["why"] == NO_EACH and not by(TILE, "lines")[x_]["taken"] and by(TILE, "lines")[x_]["why"] == EACH_NO_TILE for x_ in each_keys),
        {x_: (by("name", "lines")[x_], by("group", "lines")[x_]) for x_ in each_keys})
    T0 = _row_tag()
    ag = {k_: by(k_, "machines")["against"] for k_ in KINDS}
    import groups as GP_
    ag_specs = [ag["name"]["spec"] + GP_.tag(r_) for r_ in ({"g": "sector", "set": "sp500"}, {"g": "cluster", "set": "sp500macro", "window": "all", "res": "1D", "cadence": "1M"})]
    ag_said = [RS.vocabulary(s_) for s_ in ag_specs + ["sma:20(" + s_ + ")" for s_ in ag_specs]]
    chk("A NAME'S LINE AGAINST ITS GROUP IS A NAME'S: taken by a name, its one choice the groupings a name's group is read in; a group, a sector and a lifelong circle greyed in words (each member ÷ the others is it for every member); "
        "written with any grouping's tag it is a line a rule says, as the chart writes it, and so is a machine over it",
        ag["name"]["taken"] and ag["name"]["groupings"] == list(GROUPINGS) and all(not ag[k_]["taken"] and ag[k_]["why"] == AGAINST_NO_GROUP for k_ in GROUPS) and not ag["universe"]["taken"]
        and all(v_ is not None and "refused" not in v_ and v_["family"] == "line" for v_ in ag_said) and I.spoken(ag_specs[0]) == "(close / the geometric average of the others of its group)", (ag, ag_said))
    ot = {k_: by(k_, "machines")["othersof"] for k_ in KINDS}
    ot_specs = [ot["name"]["spec"] + GP_.tag(r_) for r_ in ({"g": "sector", "set": "sp500"}, {"g": "cluster", "set": "sp500macro", "window": "all", "res": "1D", "cadence": "1M"})]
    ot_said = [RS.vocabulary(s_) for s_ in ot_specs + ["sma:20(" + s_ + ")" for s_ in ot_specs]]
    chk("THE OTHERS OF ITS GROUP IS AN INDICATOR: one head, nothing chosen but its one choice, the grouping - taken by a name, greyed for a group in words; written with a grouping's tag it is a line a rule says, and so is a machine over it; "
        "close ÷ the others of its group is the preset written with the ratio of the close and it",
        ot["name"]["taken"] and ot["name"]["class"] == "indicator" and ot["name"]["groupings"] == list(GROUPINGS) and all(not ot[k_]["taken"] and ot[k_]["why"] == OTHERS_NO_GROUP for k_ in GROUPS)
        and all(v_ is not None and "refused" not in v_ and v_["family"] == "line" for v_ in ot_said) and ag["name"]["class"] == "preset" and ag["name"]["spec"] == "close~/~" + ot["name"]["spec"], (ot, ot_said))
    unread = []
    for kind in ("group", "sector"):
        for sect, spec_of in (("parts", lambda k: k), ("lines", LN.usual), ("machines", _usual)):
            for x in S[kind][sect]:
                if x["taken"] and x.get("rule") and x.get("reads") != "composite" and x.get("how") != "each":   # a line for each member is the member's, never the ticker's group's
                    form = RS.group_word(spec_of(x["key"]))["form"].replace("{T}", T0)
                    v = RS.vocabulary(form + "~s/1D", "T")
                    reads = v is not None and "refused" not in v
                    if reads != x["row"] or (not reads and (x.get("why_row") != "not yet: " + v["refused"] or not x.get("not_yet"))):
                        unread.append((kind, x["key"], form.replace(T0, "~gT"), x["row"], v))
    chk("WHAT A GROUP'S ROW IS SAID TO READ, THE READER READS, each in the one spelling the row writes (a ratio, a saved line, a nested machine among them)", not unread, unread[:4])
    chk("...A GROUP'S OWN CHART DRAWS WHAT ITS VALUE AT A CANDLE CANNOT YET: MACD is defined, so a row of the ticker's group says not yet, never that it means nothing; net flow and a distance read on a row", by("group", "machines")["macd"]["taken"] and by("group", "machines")["macd"]["row"] is False and by("group", "machines")["macd"]["not_yet"] is True and by("group", "machines")["macd"]["why_row"].startswith("not yet: ") and by("group", "lines")["netflow"]["row"] and by("group", "lines")["smadist"]["row"], by("group", "machines")["macd"])
    chk("...ONE SPELLING: a group's close is its line, every other line its value; a machine written over its line is refused", RS.group_word("close")["form"] == "group{T}" and RS.group_word("sma:50")["form"] == "gvalue{T}(sma:50)" and RS.group_word("close~/~sma:50")["form"] == "gvalue{T}(close~/~sma:50)" and RS.group_word("$smadist:50")["form"] == "gvalue{T}($smadist:50)" and "refused" in RS.vocabulary("sma:50(group" + T0 + ")~s/1D", "T"), RS.group_word("close~/~sma:50"))
    chk("THE MEMBER: every chart's set serves the member, read as is or as its rank inside the group on view - taken exactly on a group's, a sector's and a lifelong circle's chart, greyed on a name's chart with its reason in words (a saved rule of the member restored on a name's chart finds its subject to say)",
        all(by(k_, "subjects")["member"]["words"] == "the member" and [x["key"] for x in by(k_, "subjects")["member"]["read_as"]] == ["", "member"] and by(k_, "subjects")["member"]["taken"] == (k_ in GROUPS) and (k_ in GROUPS or by(k_, "subjects")["member"]["why"] == "this chart has no members") for k_ in CHART_KINDS) and all("member" not in by(k_, "read_as") for k_ in KINDS) and "member" not in by("name", "read_as")
        and not any(x["taken"] for f_ in ("own", "of_member") for x in by("name", "subjects")["member"]["position"][f_]),
        [by(k_, "subjects").get("member") for k_ in KINDS])
    each_row = {"src": "each(close~/~othersgeo)", "what": "above", "obj": {"num": 1}}   # a row of the member: the rule is a rule of the member

    def refusal(spec, member):
        rows = [{"src": spec, "what": "below", "obj": {"num": 100}}]
        r_ = {"buy": [{"while": [each_row] if member else [{"src": "close", "what": "above", "obj": {"num": 1}}], "exec": "next_open"}], "sell": [{"while": rows, "exec": "next_open"}]}
        try:
            RL.check(r_)
        except ValueError as e:
            return str(e)
        return None
    agree = []
    for k_ in CHART_KINDS:
        for it in S[k_]["subjects"]:
            for form, member in (("own", False), ("of_member", True)):
                for x in (it.get("position") or {}).get(form, []):
                    said_no = refusal(x["spec"], member)
                    if x["taken"] and said_no is not None:
                        agree.append((k_, it["key"], form, x["key"], "taken but refused", said_no))
                    if not x["taken"] and x["why"] in (RL.GROUP_LEG.get(x["spec"]),) and said_no != x["why"]:
                        agree.append((k_, it["key"], form, x["key"], x["why"], said_no))
    chk("A POSITION ROW'S SUBJECT IS SAID AND TRUE, ONE TABLE: what the set offers of the position under each subject rules.check reads; what it greys for one leg's facts it refuses in the same words; "
        "on a group's chart this chart's position in a rule of the member is the group's (its value, candles held), the member's the member's leg (all four parts); a rule of no member reads no group's position, refused in words",
        not agree and [x["spec"] for x in by("group", "subjects")[""]["position"]["of_member"] if x["taken"]] == ["group:held", "group:value", "group:names"]
        and all(x["taken"] for x in by("group", "subjects")["member"]["position"]["of_member"]) and not any(x["taken"] for x in by("group", "subjects")["member"]["position"]["own"])
        and not any(x["taken"] for x in by("name", "subjects")["grp:cluster"]["position"]["own"]) and refusal("group:value", False) == RL.GROUP_NOT_MEMBER, agree)
    import basket_strategy as _bsk
    chk("A GROUP'S CHART SAYS ITS OWN LINE'S KEY: this chart's subject on every group's chart carries the key a rule of the member spells the cluster's candle with (basket_strategy.LINE), on a name's chart none",
        all(by(k_, "subjects")[""].get("line") == _bsk.LINE for k_ in GROUPS) and "line" not in by("name", "subjects")[""], [by(k_, "subjects")[""].get("line") for k_ in GROUPS])
    said_ok = [x for x in S["name"]["machines"] if x.get("rule")]
    chk("...what a rule is said to speak, it speaks", all(_rule(_usual(x["key"]))[0] and RL.family(_usual(x["key"])) == x["family"] for x in said_ok) and by("name", "machines")["boll"]["rule"] is False and by("name", "machines")["boll"]["why_rule"] == NO_WORDS, len(said_ok))
    print("RESULT:", "ALL PASS" if not fails else "FAIL")
    return not fails


if __name__ == "__main__":
    if "--selftest" in sys.argv:
        sys.exit(0 if _selftest() else 1)
    import json
    print(json.dumps(subjects(), indent=1, ensure_ascii=False))
