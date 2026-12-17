"""THE RULE LAYER (indicator first): a strategy is BUY lines and SELL lines written in
what the indicators on the chart can say.

Rules combine freely, as a language: an indicator is picked from a menu and offers what can be said of it, and the engine validates
every rule, so no rule can read ahead.

THE LANGUAGE. A rule is lines; the lines are alternatives (OR). A line is at most one WHEN (an event: the moment to act) and any number of
WHILE conditions, all of which must hold (AND); any condition can be negated (NOT). A line of conditions alone means "be in whenever
they hold". EACH LINE STATES ITS EXECUTION (library/execution.check_lines
holds the law): resting at its level, at the next open, or at the close.
A LINE MOVES ONE SIGNED POSITION: a strategy's position in a name is one signed quantity - a buy line moves it up, a sell line down. A
line's ACT says which way it moves it: it ENTERS (from nothing held: a buy line buys, a sell line sells short) or it LEAVES (all, or a
share, of what is held on the other side of nothing: a sell line sells what is long, a buy line buys back what is short). Its act said by
saying nothing is its side's own first act (ACTS: a buy line enters, a sell line leaves), so the act is written only where it is the
other one; a LEAVING line states how much it gives back - a share of what is held, or (said by saying nothing) all that remains. A line
that enters needs a way out: a leaving line on the other side.

  rule   = {"buy": [line, ...], "sell": [line, ...], "unclear": "hit" | "missed"?}    the unclear minute where one can happen
  line   = {"when": clause, "while": [cond, ...], "exec": "resting" | "next_open" | "at_close", "act": a?, "part": p?}
                                                                     a when, conditions, or both; act: the side's other act
                                                                     (a buy line's "leave", a sell line's "enter"); part (a
                                                                     leaving line's): 0 < p <= 1
  clause = side + {"what": <a word of its family>, "obj": object, "each": n?}
  side   = {"src": <a line>} + where it is read: "offset": k? (one moment, k <= 0) | "at": "entry" (one moment) |
           "take": "highest" | "lowest" with "n": n (its last n candles, ending at "offset": k?) or "since": "entry" (ending at "offset": k?)
  object = {"num": x, "per": size?} | side + {"add": side + {"k": x}?}   obj only where the word takes one: a number - per a candle size
                                                                     where the line is an amount over its candle's trading time - or a line
                                                                     it is comparable with, plus k times a line counted in its units
  cond   = clause + {"not": bool}
         | {"fact": "delay", "op": "<=" | ">=", "r": n, "not": bool} the swing event's delay in candles (a line whose when is a swing event)

THE LANGUAGE IS TWO IDEAS (a visual language whose few generic words at a low level
say any condition). A SIDE - the row's line or its object, or a line added to the object -
READS ITS LINE AT ONE MOMENT: its OFFSET (0, said by saying nothing, the candle the row is read at; -1 the one of ITS OWN candles before it;
never ahead - the door has no future) or AT ENTRY (as known at the close that decided the buy; a sell line's) - OR AS
THE HIGHEST / LOWEST OVER A STRETCH of its candles: its LAST n (2 or more) ending at its offset ("the close is above the highest high of the
last 5, ending 1 back" - the breakout), or SINCE ENTRY - every candle from the one the buy filled in, ending at its offset (a sell line's:
"the close is below the highest high since entry + -2.5 x the ATR at entry" - the trailing stop). A ROW HOLDS ON EACH OF ITS LAST n CANDLES
when asked ("each": n, 2 or more, a while-word's): both sides step back together, one of their own candles at a time (a moment read at
entry stays there) - "the close is below the open, on each of the last 3 candles" = three red candles. The same line on both sides read
another way is a line against itself: SMA 200 above SMA 200 1 back. Deleted with it (2026-10-18): 'last n', whose meaning the word chose
(every value of one side against every value of the other: the lowest of a subject above, the highest of an object below) - a strategy
written with it is refused by name, to add again; the position-held and last-trade rows - the book's lines say them.
A NUMBER PER A CANDLE SIZE (the candle duration is set on the per part): a line whose value is an AMOUNT
OVER ITS CANDLE'S TRADING TIME - volume, dollar volume, a change from one candle to the next, and their linear averages (SMA, EMA, WMA,
Hull) - is compared with a number only per a candle size: "SMA 30 of volume is above 0.5 M shares per 1-day candle". The engine converts
the number for each candle the line reads: times the share of that size's candle the candle trades in (a 4h candle its part of the 1-day
candle holding it, a 1-week candle the 1-day candles it holds added up - each candle's own trading minutes, the calendar's), averaged as
the line averages its candles. So the number means the same on every chart; on candles of the size it names it is the number itself. Read
at one moment (a stretch's highest has no one candle's trading time); an average no number converts exactly (adaptive, volume-weighted) is
compared with lines only. A price, a level, the book's lines take a bare number.
THE BOOK'S LINES, read as they stand (no offset, no at entry, no highest / lowest, no each): position:entry - the price the position was
entered at, in its security's price (a long's buy, a short's sale); position:sold - the share of it given back so far (sold of a long,
bought back of a short); position:held~s/<size> - the closes of that size's candles since the entry filled (the chart's when no size: the
candle the fill lies in and each after it, once ended) - a leaving line's, an entry being decided while nothing is held; trade:gain - the
last closed trade's gain in percent (a short gains when the price falls), any line's (not known before the first trade: a row on it then
satisfies nothing, negated or not). At entry and since entry are a leaving line's too.
+ k x LINE (one form covers both cases below): an object plus k times another line counted in its units - a price plus
a distance in that price ("the entry price + -1.5 x the ATR at entry"), a volume plus a volume ("the volume 1 back + 0.15 x the volume 1
back" - what 'greater by 15%' said, deleted with it).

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
              volume, beta, wiggle), a ratio of two indicators, a line's change per candle (~d), the position's lines.
              when: crosses above / below a number or another line it is comparable with; while: is above / below a number or such a line.
  A LINE AGAINST ANOTHER LINE (an EMA 50 daily crossing a comparable line): two
  lines are COMPARABLE when they measure the same thing (measures) - the price (the candle's open, high, low, close, an average of them,
  the position's entry price) of the same security (the chart's own, or the same ticker's on another source: SPY's lines with SPY's, never
  with AAPL's price), its volume with its volume, dollar volume with dollar volume, a level with its own kind (RSI 14 with RSI 28 - a level
  in its security's price, the ATR, only on the same security), a change with the change of the same thing; a line with itself (at another
  offset). Each read at its own candles as known at the rule's close (EMA 50 daily against EMA 20 weekly: the week as of its last
  completed one), the rule checking at the finest of them. A line ADDED to an object is in its UNITS (units): the ATR - a distance in its
  security's price - adds to that security's price but is never compared with it. Not words: rising / falling - a
  line above itself 1 back says it.
WHAT THE WORDS MEAN, at a candle's close t, from values known at that close (the candle before t is t-1): above = every value of the
subject above every value of the object (each plus k x its added line) at t; crosses above = above at t and not at t-1. A value not known
yet satisfies nothing, negated or not. A line can rest when one of its rows is the traded security's candle reaching a level known before
the candle trades - its high above / its low below the object (the swing events have their own levels): the order rests there.

THE RUNNING IS THE ENGINE'S (library/rule_strategy.py). This module is the language alone: its words, its check (loud on anything it does
not say) and its spec. A rule written before the vocabulary (lines of "on" / "if") is refused: remove the strategy and add it again (no
backward-compatibility scaffolding); one written before each line stated its execution likewise.

Run the rigs: python library/rules.py --selftest
"""
import sys
import env  # noqa: E402,F401                        # where this process stands: where its starter named it, else a session's own (env.stand_as)


OPS = {">": lambda a, b: a > b, "<": lambda a, b: a < b, ">=": lambda a, b: a >= b, "<=": lambda a, b: a <= b}
SWING_EVENTS = ("upturn", "downturn", "breakup", "breakdown")
EXECS = ("resting", "next_open", "at_close")          # execution.ENTRIES: what a line can state

# each family's words: what -> (the words shown, the object it takes: None | "number" | "line" | "number|line"); a when-word is a moment
# ("crosses above": true on one candle), a while-word a state ("is above": true as long as it holds) - the editor shows the two groups
WORDS = {
    "swings": {"when": {"upturn": ("turns up", None), "downturn": ("turns down", None), "breakup": ("breaks up", None), "breakdown": ("breaks down", None)},
               "while": {"up_swing": ("is in an up-swing", None), "down_swing": ("is in a down-swing", None)}},
    "macd": {"when": {"cross_up_signal": ("line crosses above the signal", None), "cross_down_signal": ("line crosses below the signal", None),
                      "cross_up_zero": ("line crosses above zero", None), "cross_down_zero": ("line crosses below zero", None)},
             "while": {"above_signal": ("line is above the signal", None), "below_signal": ("line is below the signal", None),
                       "above_zero": ("line is above zero", None), "below_zero": ("line is below zero", None)}},
    "line": {"when": {"cross_up": ("crosses above", "number|line"), "cross_down": ("crosses below", "number|line")},
             "while": {"above": ("is above", "number|line"), "below": ("is below", "number|line")}},
    "rank": {"when": {"enter": ("enters the top", "number"), "leave": ("leaves the top", "number"),
                      "enter_bottom": ("enters the bottom", "number"), "leave_bottom": ("leaves the bottom", "number")},             # A RANK IN A UNIVERSE (rank.py, 2026-10-21): a place, 1 the largest - against a count
             "while": {"top": ("is within the top", "number"), "nottop": ("is outside the top", "number"),
                       "bottom": ("is within the bottom", "number"), "notbottom": ("is outside the bottom", "number")}},   # ONE LINE OF PLACES READ FROM EITHER END: the bottom the same chip's place counted from the smallest (group_facts.place_among)
}
OBJECTS = {"number": "a number", "line": "a line it is comparable with"}   # what a word's object may be
CANDLE_PARTS = {"open": "price", "high": "price", "low": "price", "close": "price", "volume": "vol", "dollars": "vol"}   # THE CANDLE'S FACTS, THE ONE OWNER: what the market reports for a candle, each existing with the candle - the pane a line of it draws on; what each measures is its machine's declaration (indicators.REGISTRY), its words the machines' (indicators.WORDS). Nothing computed from them is one: the money flow is an indicator (AMOUNTS)
AMOUNTS = ("flow",)                                  # A MACHINE WHOSE LINE IS AN AMOUNT OF ITS CANDLE (indicators.FLOW, the candle's money flow, signed dollars): an amount over its candle's trading time as the candle's own dollars are (per_chain); what it measures is its declaration
BOOK = {"position:entry": ("price", "leave"), "position:sold": ("sold", "leave"), "position:held": ("held", "leave"), "position:value": ("value", "any"), "position:names": ("names", "any"), "trade:gain": ("gain", "any"),
        "group:entry": ("price", "leave"), "group:sold": ("sold", "leave"), "group:held": ("held", "any"), "group:value": ("value", "any"), "group:names": ("names", "any")}   # THE BOOK'S LINES (2026-10-17 / 2026-10-18): what each measures and whose line it is - the position's a leaving line's, the last trade's any line's; THE POSITION'S VALUE any line's (it has one whenever something of its subject is held); position: the leg the rule runs for, group: all a rule of the member holds of the group together
VALUES = ("position:value", "group:value")           # THE POSITION'S VALUE (rule_strategy.Worth): read like a line - at an offset, the highest / lowest of its last n or since the position's entry
NAMES = ("position:names", "group:names")           # THE NAMES HELD (rule_strategy.Worth.count): a count - 0 while nothing is held, known at every close - read as it stands or at an offset, never as a stretch
NAMES_STANDS = "the names held are a count at one close: read it as it stands or at an offset - no at entry, no highest / lowest"
GROUP_LEG = {"group:entry": "a rule of the member holds a leg of each member: several legs have no one entry price - read the member's",
             "group:sold": "a rule of the member holds a leg of each member: several legs have no one share sold - read the member's"}   # the position's parts that are one leg's facts, under the group's subject: refused in the words the editor greys them with (subjects)
LINE_NOT_MEMBER = "the cluster's candle is read through its own line only in a rule of the member: in this rule it is the chart's own candle - read it under this chart"   # the line's key in a row of a rule that holds no member
GROUP_NOT_MEMBER = "this rule reads no member's line: it holds this chart itself, one instrument - read its position under this chart"   # all a rule holds of a group, in a rule that holds no member
VALUE_AT_ENTRY = "the position's value is 100 at its entry: read it at an offset, or its highest / lowest"
ACTS = {"buy": ("enter", "leave"), "sell": ("leave", "enter")}   # A LINE'S ACT, each side's first its own (said by saying nothing): a buy line enters, a sell line leaves - the other is written
ACT_WORDS = {("buy", "enter", False): "buys", ("buy", "leave", False): "buys back all that is short", ("buy", "leave", True): "buys back a share of what is short",
             ("sell", "leave", False): "sells all that remains", ("sell", "leave", True): "sells a share of what is held", ("sell", "enter", False): "sells short"}   # THE ONE TABLE OF A LINE'S ACT IN WORDS: (side, act, gives back a share) -> its words; the editor's menu, the line's sentence
SHARE_WORDS = {"buy": "buys back %s of what is short", "sell": "sells %s of what is held"}   # a leaving line's share said as its number
NO_WAY_OUT = "a line that %s needs a way out: a %s line that %s - none is written"
STRATEGY_NOT_ON_A_CHART = "a strategy that trades a collection draws nothing on a chart: view it in the Strategy pane, where the chart area is every name it traded"   # a chart draws a RULE (every entry on what it shows); a rule asked with a collection is a strategy - refused at the chart's readers (engine_chart), never drawn
MEMBER_OVER_COLLECTION = "a rule of the member trades inside the group on view: over a collection it is not built yet"   # a row reading a line drawn for each member, in a strategy that trades a collection: refused, never run
SIDE_OF = {"buy": 1, "sell": -1}                     # the way a side moves the one signed position
TAKES = ("highest", "lowest")                        # how a stretch of a line's candles is read (2026-10-18)
TIMED = ("volume", "dollars", "change of price", "change of volume", "change of dollars")   # what a line measures when its value is an amount over its candle's trading time
LINEAR = ("sma", "ema", "wma", "hull")               # the averages of such an amount a number converts through exactly
READING = ("offset", "at", "take", "n", "since")     # where a side reads its line
LAST_GONE = "'last' was replaced (2026-10-18): a side reads the highest or the lowest of its last n candles, or a row holds on each of its last n candles - remove this strategy and add it again"
HELD_GONE = "the position held and the last trade are lines now (2026-10-18): the position \u00b7 candles held, the last trade \u00b7 gain - remove this strategy and add it again"
FACT_LEVELS = ("breadth",)                           # a universe's line (breadth.py, 2026-10-20) that is its own kind of number; a machine's measure is its declaration (indicators.REGISTRY)
RATIO_SEP = "~/~"                                    # indicators.RATIO_SEP: a ratio of two indicators is a line


def act_of(side, ln):
    """A line's act: 'enter' or 'leave' - its side's own first act when it says none (ACTS)."""
    return ln.get("act", ACTS[side][0])


def act_words(side, ln):
    """A LINE'S ACT IN WORDS (ACT_WORDS, the one table): 'sells short', 'buys back all that is short', a leaving line's share as its number
    ('sells 50% of what is held'); its side's first act whole ('buys', 'sells all that remains')."""
    a = act_of(side, ln)
    if "part" in ln and _num(ln["part"]):
        return SHARE_WORDS[side] % ("%g%%" % round(100 * ln["part"], 6))
    return ACT_WORDS[(side, a, "part" in ln)]


def entering(rule):
    """The lines that enter, {(side, i)}: a buy line that buys, a sell line that sells short."""
    return {(side, i) for side in ("buy", "sell") for i, ln in enumerate(rule.get(side) or []) if act_of(side, ln) == "enter"}


_OF_TEXT = {}                                                   # (the reading, a spec's text) -> its answer: a fact of the text, read once per process (a rule asks it at every step)


def _of_text(read, spec):
    """`read` of a spec's text, once per text: what a text says never changes, so a run's every step asks the dictionary, not the parser.
    Anything but a text says nothing (None)."""
    if not isinstance(spec, str):
        return None
    key = (read.__name__, spec)
    if key not in _OF_TEXT:
        _OF_TEXT[key] = read(spec)
    return _OF_TEXT[key]


def book_line(spec):
    """The book's line a spec names ('position:held~s/1D' -> 'position:held'), or None."""
    return _of_text(_book_line, spec)


def _book_line(spec):
    import indicators as _ind
    base = _ind.split_source(spec)[0]
    return base if base in BOOK else None


def family(spec):
    """The family whose words a line speaks, read off its spec's name (indicators.spec_name: a spec may have no parameters - wiggle)
    - None for one that speaks none."""
    return _of_text(_family, spec)


def _family(spec):
    import indicators as _ind
    if _ind.is_each(spec):                                     # A MEMBER'S LINE (each): the words of the line each member reads - a rule reads it for the member, on a group's chart
        return family(_ind.split_of(_ind.split_source(spec)[0])[1])
    if _ind.ratio_sep(spec) or book_line(spec):
        return "line"
    name = _ind.spec_name(spec) or ""
    if name.startswith("swings"):
        return "swings"
    if name == "macd":
        return "macd"
    if name in ("rank", "grank"):                              # a rank in a universe, inside a group, or a group's among groups (group_facts, 2026-10-23)
        return "rank"
    if name in ("group", "gvalue", "othersgeo", "groupgeo", "placed", "highest", "lowest"):   # highest, lowest: the group's one fact of a line drawn for each member, a line; placed: how many hold a place in its group by a line - a count, a line a place is read against     # a group's own line (group_facts, 2026-10-23): a line, 100 at the candle read; its value of a line; the geometric average of its group, or of its others, one line through time
        return "line"
    if name in FACT_LEVELS:
        return "line"
    if name in _ind.REGISTRY and _ind.REGISTRY[name][3] is not None and _ind.declared(name) not in (None, _ind.SPREAD):   # a machine with one line whose declaration gives its output a unit
        return "line"
    return None


def measures(spec, chart=None):
    """WHAT A LINE MEASURES - THE UNIT OF ITS VALUE (2026-10-09; one declaration per machine, 2026-11-17): two lines are comparable when
    their units are equal. ("price", security) - a price: the candle's open, high, low, close, an average of them, the position's entry
    price - its source's (~s) security or the chart's; ("volume", security) its shares; ("dollars",) dollar volume, any security's;
    (name, security) - a level in its security's price (indicators.PRICED); (word,) - a level that is its own kind of number (RSI is RSI on
    any security, a return, a log), the position's share sold; a machine whose output has its input's unit measures its input; a total over
    n candles its input's unit per n candles; a change per candle (~d) the change of what its line measures; None - a line nothing else
    compares with (swings, MACD, a spread). Each machine's unit is its declaration (indicators.REGISTRY), read by unit_of alone. `chart` =
    the chart's security; None when not known (a line with no source then measures the chart's, whichever that is). A unit's security is
    a security read (_security): two spellings of one security are one unit."""
    bk = book_line(spec)
    if bk:
        return ("price", _security(chart)) if BOOK[bk][0] == "price" else (BOOK[bk][0],)
    if family(spec) != "line":
        return None
    return unit_of(spec, chart)


def unit_of(spec, chart=None):
    """THE UNIT OF A LINE'S VALUE, BY ITS MACHINES' DECLARATIONS ALONE (indicators.REGISTRY's last field), whatever words the line speaks:
    the unit of its innermost line, carried out through each machine around it - its input's (INPUT), its input's per n candles (TOTAL),
    its own (a part's quantity, PRICED, its own word), none (SPREAD, None). measures (what a rule may compare) and drawn (where a line is
    drawn) both read it."""
    import indicators as _ind
    bk = book_line(spec)
    if bk:
        return ("price", _security(chart)) if BOOK[bk][0] == "price" else (BOOK[bk][0],)
    if _ind.is_each(spec):                                     # a member's line: the unit of the line each member reads
        return unit_of(_ind.split_of(_ind.split_source(spec)[0])[1], chart)
    ext = _ind.extreme_of(spec)
    if ext is not None:                                        # the highest or the lowest among the members: counted in the line's own unit
        return unit_of(ext[1], chart)
    rt = _ind.split_ratio(spec)
    if rt is not None:                                          # A RATIO (2026-10-20): its own kind of number - what A measures over what B measures;
        outers, a, b = rt                                       # A DISTANCE (2026-10-21, A~%~B = A / B - 1): a share, signed - its own kind too; the machines around it carry its unit out
        ma, mb = (unit_of(_ind._OPERAND.match(p).group(1), chart) for p in (a, b))
        m = None if (ma is None or mb is None) else ("distance" if _ind.ratio_sep(spec) == _ind.DIST_SEP else "ratio", ma, mb)
        for o in reversed(outers):
            m = (("change of " + m[0],) + m[1:] if m is not None else None) if o == "~d" else _carried(o, m, chart)
        return m
    base, tk, _res = _ind.split_source(spec)
    core, k = _ind.split_deriv(base)
    m = _unit_of_core(core, tk or chart)
    return m if (m is None or not k) else ("change of " * k + m[0],) + m[1:]


def _carried(own, m, sec, under=True):
    """The unit of machine `own` (its name and numbers) over a line of unit `m` (None: a line of no unit; `under` False: no line under it,
    the candles): its declaration applied."""
    import indicators as _ind
    name = _ind.spec_name(own)
    d = _ind.declared(name)
    if d == _ind.INPUT:
        return m if under else ("price", sec)
    if d == _ind.TOTAL:
        return None if m is None else (m if len(m) > 1 else m + (None,)) + ((PER, int(_ind.parse_spec(own)[1][0])),)   # its input's quantity per n candles: the window rides as its own part, the quantity and its security where they were
    if d == _ind.PRICED:
        return (name, sec)
    if d in _ind.PARTS_MEASURE:
        if under:
            return None
        return ("dollars",) if d == "dollars" else (d, sec)
    if d is None or d == _ind.SPREAD:
        return None
    return (d,)


def _security(sec):
    """THE SECURITY A UNIT NAMES, at the place a unit takes it in - a line's subject or the chart's: a kept id its record's id
    (dataset_query.own_name), any other value as written - so every comparison of units (same_units, the rule's check, a fill's print)
    compares securities, whatever path the line came by."""
    if not isinstance(sec, str):
        return sec
    import dataset_query as dq
    return dq.own_name(sec)


def _unit_of_core(core, sec):
    import indicators as _ind
    sec = _security(sec)                                        # where every unit takes in its security
    name = _ind.spec_name(core)
    own, inner = _ind.split_of(core)
    if name in ("group", "gvalue", "othersgeo", "groupgeo"):    # a group's line measures its own grouping (2026-10-23): comparable with its own averages alone
        import group_facts as _gf
        sp = _gf.split(core)
        if sp and sp[0] == "gvalue":                            # a line it takes from its members measures what that line measures; a price is its own line's, comparable with its own averages alone
            m_ = measures(sp[2], sec)
            return ("group", _gf._g.tag(sp[1])) if (m_ and m_[0] == "price") else m_
        if sp is None and "~g" not in core:                     # a member's leaf read inside each: the group on view, the member's own
            return ("group", None)
        return ("group", _gf._g.tag(sp[1])) if sp else None
    if name in FACT_LEVELS:
        return (name,)
    if name not in _ind.REGISTRY:
        return None
    if inner is None:
        return _carried(own, None, sec, under=False)
    m_ = _ind._OPERAND.match(inner.strip())
    return _carried(own, None if (m_ is None or m_.group(2)) else unit_of(m_.group(1), sec), sec)   # one column of a machine of several carries no unit


def _reads_candles(spec):
    """Does the line read whole candles (a high, a low, a volume) anywhere in it - a side of a ratio, the line under a machine, the line
    itself - or its closes alone."""
    import indicators as _ind
    return _ind.reads_bars(spec)


NO_HIGH_LOW = "a group's line has no highs and lows"


def _measured(spec):
    """What a line measures, its changes aside (a total over n candles measures its quantity, per n candles); None when it says nothing."""
    m = measures(spec)
    if m is None:
        return None
    what = m[0]
    while what.startswith("change of "):
        what = what[len("change of "):]
    return what


def group_take(spec):
    """HOW A GROUP TAKES A LINE (amounts add up, rates average; nothing a person can select may be meaningless for its subject). 'line': a line read from
    prices alone is the group's own line's - its value on the group's path, where the chart draws it (an average, a return, a distance of prices), and so is its OPEN: its close and its open are its
    line's own. A line that reads whole candles is otherwise its MEMBERS': 'sum' for an amount (dollars, volume - what the candles' trading adds up - and their changes), 'mean' for a rate (a level of its
    own kind - IBS, the money flow ratio - a ratio or a distance of two lines). Refused by name: its high and low (its line has none); a price read from each member's own candles (an average of different
    prices is no price: a group has no price but its line); a level measured in its security's price (the ATR); a line that says nothing of what it measures.
    'each': each of a line written for one name - a line for every member, drawn on the group's chart, neither added up nor averaged."""
    import indicators as _ind
    if _ind.is_each(spec):
        return "each"
    read = _ind.bars_read(spec)
    if not read:
        return "line"
    what = _measured(spec)
    if what is None:
        raise ValueError("%s says nothing of what it measures: a group can neither add it up nor average it" % _ind.spoken(spec))
    if what in ("dollars", "volume"):
        return "sum"
    if _ind.declared(what) == _ind.PRICED:
        raise ValueError("%s is measured in its security's price: a group has no price but its line, and its line has no highs and lows" % _ind.spoken(spec))
    if what == "price":
        if read == {"open"}:
            return "line"
        if read & {"high", "low"}:
            raise ValueError(NO_HIGH_LOW)
        raise ValueError("%s is measured in each member's own price: a group has no price but its line" % _ind.spoken(spec))
    return "mean"


CIRCLE_NO_MEMBER = "a lifelong circle is no member of a universe: read its rank among the lifelong clusters"
CIRCLE_NOT_IN_GROUP = "a lifelong circle is a group, not a member of one: read its rank among the lifelong clusters"


SCALE_CARRIED = ("input", "total", "spread", "priced")       # the declarations (indicators.REGISTRY) whose output is counted in its input's units: a level over a level stays a level; any other declaration (a return, an RSI) is its own kind of number
RANK_READS = "Rank its return over n candles or its distance to its own average"
RANK_LEVEL = "%s is a price level: a name's ranks by dollars a share and a group's line is 100 at its own start, so a rank among its peers says nothing. A rank reads what has no scale: a return, a distance to an average, a ratio of a line to its own, net flow, volume, breadth"
RANK_STILL = "%s still holds each name's own share price (%s): a rank among its peers orders them by dollars a share. " + RANK_READS
OVER = {"group": "a price over a line that starts at 100", "number": "a price over a number", "price": "a price over another security's price",
        "none": "a price over a line with no scale", "under": "a number over a price"}   # why a ratio keeps a share price: what stands on its other side


def _scale(spec):
    """THE SCALE A LINE'S VALUE CARRIES FROM NAME TO NAME: (('price', security), why) - counted in a security's dollars a share, `why` None
    for a price level itself (a price, a level in its price as the ATR, a machine over one that is itself a level) or the OVER key of a ratio
    whose share price does not cancel; (None, None) - nothing that differs by a name's price. A ratio A / B (or a distance A / B - 1) has no
    scale only where A and B are counted in the same thing: the same security's price on both sides (close / its own SMA 20, close / its
    ATR), or two sides that each have none. A machine around a line keeps its scale when its output is counted in its input's units (an
    SMA, a total, a band, a change per candle); any other (a return, an RSI) is its own kind of number. Inside each(...), the line each
    member reads."""
    import indicators as _ind
    spec = _ind.resolve(spec)
    if _ind.is_each(spec):
        return _scale(_ind.split_of(_ind.split_source(spec)[0])[1])
    ext = _ind.extreme_of(spec)
    if ext is not None:                                          # the highest or the lowest among the members of a line is counted in that line's own units
        return _scale(ext[1])
    rt = _ind.split_ratio(spec)
    if rt is None:
        bare = spec.strip()
        if bare.startswith("(") and bare.endswith(")") and _ind.split_ratio(bare[1:-1]) is not None:   # a ratio written as one side of another
            return _scale(bare[1:-1])
        what = _measured(spec)
        if what == "price" or _ind.declared(what) == _ind.PRICED:
            m = measures(spec)
            return ("price", m[1] if len(m) > 1 else None), None
        base = _ind.split_source(spec)[0]
        if what is None and _ind.declared(_ind.spec_name(base)) in (_ind.INPUT, _ind.SPREAD):   # a machine that says nothing a rule reads, counted in its line's units (a band, MACD, a spread): a level when its line is
            inner = _ind.split_of(base)[1]
            return (("price", None), None) if inner is None else _scale(inner)
        return None, None
    outers, a, b = rt
    (sa, wa), (sb, _wb) = (_scale(_ind._OPERAND.match(p).group(1)) for p in (a, b))
    if sa == sb:
        s, why = None, None
    elif sb is None:
        s = sa
        bside = _ind._OPERAND.match(b).group(1)
        mb = _measured(bside)
        why = "number" if _number(bside) else "group" if mb == "group" else "none"
    elif sa is None:
        s, why = sb, "under"
    else:
        s, why = sa, "price"
    for o in reversed(outers):                                  # innermost machine first
        if s is None:
            break
        if o != "~d" and _ind.declared(_ind.spec_name(o)) not in SCALE_CARRIED:
            s, why = None, None
    return s, why


def _number(text):
    try:
        float(text)
        return True
    except ValueError:
        return False


def rank_refusal(spec):
    """A RANK READS WHAT HAS NO SCALE (nothing a person can select may be meaningless): why a place among peers by this line means nothing,
    in words, or None when it means something. A price level, or a machine over one that is itself a level (SMA 50, the ATR), ranks a name by dollars a share, and a group's line is 100 at its own start.
    A PRICE OVER ANOTHER LINE IS STILL A PRICE LEVEL: a ratio has no scale only where its two sides are counted in the same thing, so that it cancels (_scale) - each member ÷ the others (its close over
    the others' line, 100 at the group's birth) and an SMA of it order the members by their share prices. What removes the scale has a rank: a return over n candles, a distance to its own average, a
    ratio of a line to its own, net flow, volume, breadth. The one owner: every reader of a rank (a universe's, a group's, a member's, a lifelong cluster's, a ranked box) asks it."""
    import indicators as _ind
    s, why = _scale(spec)
    if s is None:
        return None
    if why is None:
        return RANK_LEVEL % _ind.spoken(spec)
    return RANK_STILL % (_ind.spoken(spec), OVER[why])


ACROSS_LEVEL = "%s is a price level: a name's is its dollars a share and a group's line is 100 at its own start, so the %s among the members says nothing. The %s among the members reads what has no scale: a return, a distance to an average, a ratio of a line to its own, net flow, volume, breadth"
ACROSS_STILL = "%s still holds each name's own share price (%s): the %s among the members is just the %s one. The %s among the members reads what has no scale: a return over n candles or a distance to its own average"


def across_refusal(spec, name=None):
    """A RANK READS WHAT HAS NO SCALE, ACROSS THE MEMBERS TOO: why the highest or the lowest among a group's members by this line means nothing, in words, or None when it
    means something. The same law and the same reading of the line's scale as a rank (rank_refusal: one owner, _scale) - the highest among the members of a line that keeps each
    name's share price is just the highest-priced member. `name`: highest or lowest, or None for either."""
    import indicators as _ind
    s, why = _scale(spec)
    if s is None:
        return None
    word = name or "highest or lowest"
    if why is None:
        return ACROSS_LEVEL % (_ind.spoken(spec), word, word)
    priced = {"highest": "highest-priced", "lowest": "lowest-priced"}.get(name, "highest- or lowest-priced")
    return ACROSS_STILL % (_ind.spoken(spec), OVER[why], word, priced, word)


def units(spec, chart=None):
    """WHAT A LINE IS COUNTED IN (2026-10-17, '+ k x line'): what may be added to it - its unit (unit_of, its machines' declarations), its
    changes aside, a level measured in its security's price (the ATR) counted in that price. None: a line nothing adds to (a ratio, MACD,
    swings)."""
    import indicators as _ind
    bk = book_line(spec)
    if bk:
        return ("price", _security(chart)) if BOOK[bk][0] == "price" else (BOOK[bk][0],)
    if family(spec) != "line" or _ind.ratio_sep(spec):
        return None
    base, tk, _res = _ind.split_source(spec)
    m = _unit_of_core(_ind.split_deriv(base)[0], tk or chart)
    return ("price",) + m[1:] if (m is not None and _ind.declared(m[0]) == _ind.PRICED) else m


def drawn(spec):
    """WHERE A LINE IS DRAWN (2026-11-17, an indicator is drawn where what it measures is drawn): 'over' - on the pane of the line it is an
    indicator of, when its unit equals that line's (unit_of, the machines' one declaration: an average, a lag, a band of a line, an RSI of an
    RSI - read against it, a crossing on the picture is a crossing); 'candles' - a machine of the candles whose unit is their price, on them;
    'own' - a pane of its own: a unit of its own (an RSI of a price, a return, a total over n candles, a rank, a count), a ratio or a distance
    itself, a change per candle. Inside each(...), the line every member reads; a strategy's marks are on its candles. By the unit alone,
    never a line's name on the page."""
    import indicators as _ind
    base = _ind.split_source(_ind.resolve(spec))[0]
    if base.startswith("rule:") or family(base) == "swings":
        return "candles"
    if _ind.is_each(base):
        base = _ind.split_of(base)[1]
    if _ind.split_deriv(base)[1]:
        return "own"                                            # a change per candle: its own kind
    rt = _ind.split_ratio(base)
    if rt is not None:
        if not rt[0] or rt[0][0] == "~d":
            return "own"                                        # a ratio or a distance itself, or a change of one
        inner = _ind.join_ratio(rt[0][1:], rt[1], rt[2], _ind.ratio_sep(base))
    else:
        inner = _ind.split_of(base)[1]
    m = unit_of(base)
    if m is None:
        return "own"
    if inner is None:
        return "candles" if m == unit_of("close") else "own"
    return "over" if m == unit_of(inner) else "own"


PER = "per candles"                                  # a unit's part saying it is its quantity totalled over n candles: (PER, n)


def windows(m):
    """The windows a unit is totalled over, outermost last: (n, ...) - () for a unit of one candle."""
    return tuple(x[1] for x in m[1:] if isinstance(x, tuple) and len(x) == 2 and x[0] == PER)


def comparable(a, b, chart=None):
    """May a rule compare line `a` with line `b` (crosses above, above ...)? A line with itself (read at another offset - check refuses one
    at the same), or two lines that measure the same thing (measures). With the chart not known, a line with no source may be any
    security's: only the chart's engine (rule_strategy.facts with the chart) can refuse it."""
    if a == b:
        return family(a) == "line"
    ma, mb = measures(a, chart), measures(b, chart)
    if ma is None or mb is None or ma[0] != mb[0] or windows(ma) != windows(mb):   # a total over n candles with a total over the same n alone
        return False
    if ma[0] == "ratio":                                        # a ratio with a ratio of the same things (2026-10-20)
        return ma == mb
    return len(ma) == 1 or ma[1] is None or mb[1] is None or ma[1] == mb[1]


def same_units(a, b, chart=None):
    """May line `b` be added to line `a` (k x b)? Both counted in the same units (units), the security not known on one side taken as
    any."""
    ua, ub = units(a, chart), units(b, chart)
    if ua is None or ub is None or ua[0] != ub[0] or windows(ua) != windows(ub):
        return False
    return len(ua) == 1 or ua[1] is None or ub[1] is None or ua[1] == ub[1]


def add_refused(obj, add, chart=None, act=None):
    """MAY LINE `add` BE ADDED TO THE OBJECT `obj` (+ k x line) in a line whose act is `act`: None, or why not in words - the one answer the
    rule's check and the editor's menu both ask (the vocabulary serves it), so the menu offers exactly what the check takes."""
    import indicators as _ind
    if family(add) != "line":
        return "%s is not a line that can be added" % _ind.spoken(add)
    bad = _side_bad({"src": add}, act)
    if bad:
        return bad
    if not same_units(obj, add, chart):
        return "%s is not counted in %s's units - a line adds only what is counted as it is (a price and a distance in that price, the ATR; a volume and a volume)" % (_ind.spoken(add), _ind.spoken(obj))
    return None


def per_chain(spec, chart=None):
    """IS A LINE'S VALUE AN AMOUNT OVER ITS CANDLE'S TRADING TIME (2026-10-18), and how the share of a candle's worth is built for it:
    (timed, chain) - timed when it measures an amount (TIMED); chain the averages between its value and the candle's own amount, innermost
    first (['sma:30'] for SMA 30 of volume, [] for the volume itself; a change from one candle to the next is the candle's own amount), or
    None when no number converts exactly (an adaptive or a weighted average of it)."""
    import indicators as _ind
    m = measures(spec, chart)
    if m is None or m[0] not in TIMED:
        return False, None
    core, chain = _ind.split_deriv(_ind.split_source(spec)[0])[0], []
    while True:
        own, inner = _ind.split_of(core)
        name = _ind.spec_name(own)
        if inner is None:
            if name in CANDLE_PARTS or name in AMOUNTS:
                return True, chain[::-1]
            if name in LINEAR:                                  # an average of the close: its change is the candle's
                return True, (chain + [own])[::-1]
            return True, None
        if name not in LINEAR:
            return True, None
        chain.append(own)
        m_ = _ind._OPERAND.match(inner.strip())
        if m_ is None or m_.group(2):
            return True, None
        core = _ind.split_deriv(m_.group(1))[0]


CLASSES = ("fact", "indicator", "preset")              # A MENU ENTRY IS ONE OF THREE: a fact of the candle, an indicator (one definition, nothing chosen), a preset (a saved spelling in which something is chosen)
OPEN = "§"                                        # what an open place (a hole: {n}, {line}) is read as by the class
_HOLE = __import__("re").compile(r"\{[^{}]+\}")
_ONE_HEAD = __import__("re").compile(r"[a-z][a-z0-9]*(:%s(,%s)*)?(\(%s\))?" % ((OPEN,) * 3))
_ONE_OPERATOR = __import__("re").compile(r"%s(~/~|~%%~)%s|%s~d" % ((OPEN,) * 3))


def klass(spelling):
    """WHAT A MENU ENTRY IS, from its spelling - asked of the registry's words and the saved lines, never of a chip: a FACT is a candle's own (CANDLE_PARTS); an INDICATOR is one head with
    every number and every input open ('sma:{n}', 'each({line})', '{a}~/~{b}': nothing chosen); anything else is a PRESET, a saved spelling in which something is chosen - more than one head,
    an input filled, a number fixed, a saved line named, a source or a grouping written. An open place is written {name}."""
    if spelling in CANDLE_PARTS:
        return "fact"
    t = _HOLE.sub(OPEN, spelling)
    if _ONE_HEAD.fullmatch(t) or _ONE_OPERATOR.fullmatch(t):
        return "indicator"
    return "preset"


def own_base(spec):
    """A GROUP'S BARE LINE IS ITS OWN BASE (group_facts: the path of the candle's members, scaled to 100 at that candle): 100 at every candle, so a number or the line itself against it is a constant. Only a machine over it says anything."""
    import group_facts as _gf
    import indicators as _ind
    base = _ind.split_source(spec)[0] if isinstance(spec, str) and "~g" in spec else None
    sp = _gf.split(base) if base is not None else None
    return sp is not None and sp[0] == "group" and sp[2] is None


def vocabulary(spec):
    """What the editor offers for an indicator: {"family", "when": [[what, words, obj]], "while": [...]} - or None when it speaks none."""
    f = family(spec)
    if f is None:
        return None
    takes = (lambda o: "line" if o == "number|line" else o) if own_base(spec) else (lambda o: o)
    return {"family": f, "when": [[w, t, takes(o)] for w, (t, o) in WORDS[f]["when"].items()], "while": [[w, t, takes(o)] for w, (t, o) in WORDS[f]["while"].items()]}


def _whole(x):
    return isinstance(x, int) and not isinstance(x, bool)


def _num(x):
    return isinstance(x, (int, float)) and not isinstance(x, bool)


def _side_bad(d, act):
    """WHERE A SIDE READS ITS LINE: at one moment - an offset (0, or a number of its candles before: the door
    has no future) or at entry (a leaving line's) - or the highest / lowest over a stretch: its last n candles (2 or more) ending at an
    offset, or since entry (a leaving line's) ending at one; the book's lines as they stand (the position's a leaving line's; the candles
    held on the chart's candles or a size it names). `act`: the act of the line the side is in."""
    import indicators as _ind
    who = d["src"]
    if "last" in d:
        return LAST_GONE
    bk = book_line(who)
    if bk:
        if bk in GROUP_LEG:
            return GROUP_LEG[bk]
        if BOOK[bk][1] == "leave" and act != "leave":
            return "%s: the position's - a leaving line's (an entry is decided while nothing is held)" % _ind.spoken(who)
        _b, tk, res = _ind.split_source(who)
        if tk or (res is not None and (BOOK[bk][0] != "held" or not _size_ok(res))):
            return "%s: the book's line is its own - only the candles held may name a candle size" % _ind.spoken(bk)
        if bk in NAMES:                                           # the names held: a count at one close, as it stands or at an offset
            if any(k in d for k in ("at", "take", "n", "since")):
                return NAMES_STANDS
            return _reading_bad(d, who, "leave")
        if bk in VALUES:                                          # the position's value is read like a line, since entry the position's own
            if d.get("at") is not None:
                return VALUE_AT_ENTRY
            if "since" in d and d["since"] != "entry":
                return "%s: a stretch since entry, got since %r" % (who, d["since"])
            return _reading_bad(d, who, "leave")                   # since entry is the position's own: any line's, as the value is
        if any(k in d for k in READING):
            return "%s is read as it stands: no offset, no at entry, no highest / lowest" % _ind.spoken(who)
        return None
    return _reading_bad(d, who, act)


def _reading_bad(d, who, act):
    """Where a side reads a line: an offset, at entry, or the highest / lowest of a stretch (see _side_bad)."""
    off = d.get("offset", 0)
    if not _whole(off) or off > 0:
        return "%s: an offset is 0 (the candle the row is read at) or a number of its candles before it (-1, -2 ...): %r" % (who, off)
    at, take = d.get("at"), d.get("take")
    if at is not None:
        if at != "entry":
            return "%s: a line is read at one moment - an offset or at entry - got %r" % (who, at)
        if any(k in d for k in ("offset", "take", "n", "since")):
            return "%s: at entry is one moment - no offset, no highest / lowest beside it" % who
        if act != "leave":
            return "%s at entry: a leaving line's - an entry is decided while nothing is held" % who
        return None
    if take is None:
        return "%s: a stretch of candles is read as its highest or its lowest - say which" % who if ("n" in d or "since" in d) else None
    if take not in TAKES:
        return "%s: a stretch is read as its highest or its lowest, got %r" % (who, take)
    if ("n" in d) == ("since" in d):
        return "%s: the %s of its last n candles or since entry - one of them" % (who, take)
    if "n" in d and (not _whole(d["n"]) or d["n"] < 2):
        return "%s: the last n is a number of candles, 2 or more: %r" % (who, d["n"])
    if "since" in d:
        if d["since"] != "entry":
            return "%s: a stretch since entry, got since %r" % (who, d["since"])
        if act != "leave":
            return "%s since entry: a leaving line's - an entry is decided while nothing is held" % who
    return None


def _reading(d):
    """Where a side reads its line, as one value to compare (a line against itself read the same way says nothing)."""
    return tuple(d.get(k) for k in READING)


def _clause_ok(c, part, negatable, chart=None, act="enter"):
    import indicators as _ind
    allowed = {"src", "what", "obj", "each", "last"} | set(READING) | ({"not"} if negatable else set())
    if not isinstance(c, dict) or set(c) - allowed or "src" not in c or "what" not in c:
        return "a %s is a line, one of its words and its object" % part
    f = family(c["src"])
    if f is None:
        return "%s speaks no words a rule can use" % _ind.spoken(c["src"])
    w = WORDS[f][part].get(c["what"])
    if w is None:
        return "%r is not a %s of %s (%s)" % (c["what"], part, _ind.spoken(c["src"]), ", ".join(WORDS[f][part]) or "it has none")
    if f == "swings" and any(k in c for k in READING + ("last", "each")):
        return "%s speaks of its structure's events and state at the candle the row is read at: no offset, no at entry, no highest / lowest, no each" % _ind.spoken(c["src"])
    if f == "macd" and any(k in c for k in ("take", "n", "since")):
        return "%s compares its line with its signal (or zero) candle by candle: read at one moment, not as the highest / lowest of a stretch" % _ind.spoken(c["src"])
    bad = _side_bad(c, act)
    if bad:
        return bad
    kinds = w[1].split("|") if w[1] else []
    obj = c.get("obj")
    if own_base(c["src"]) and isinstance(obj, dict) and ("src" not in obj or own_base(obj["src"])):
        return "%s is 100 at every candle, its own base: a number or the line itself against it says nothing - compare it with a machine over that line" % _ind.spoken(c["src"])
    if "each" in c:
        if not _whole(c["each"]) or c["each"] < 2:
            return "on each of the last n candles: n is 2 or more, got %r" % (c["each"],)
        if part != "while":
            return "on each of the last n candles is a while-word's - a moment is true on one candle: %r" % (c["what"],)
        if book_line(c["src"]) or (isinstance(obj, dict) and book_line(obj.get("src"))):
            return "the book's lines stand as they are - no row on them holds on each of its last candles"
    if not kinds:
        return None if obj is None else "%r takes no object" % (c["what"],)
    if not isinstance(obj, dict):
        return "%r takes %s" % (c["what"], " or ".join(OBJECTS[k] for k in kinds))
    num = "number" in kinds and "num" in obj and not (set(obj) - {"num", "per"}) and _num(obj["num"])
    line = "line" in kinds and isinstance(obj.get("src"), str) and not (set(obj) - {"src", "add", "last"} - set(READING))
    if not (num or line):
        return "%r takes %s" % (c["what"], " or ".join(OBJECTS[k] for k in kinds))
    if num:
        timed, chain = per_chain(c["src"], chart)
        if obj["num"] == 0 and "per" not in obj:                       # ZERO IS ZERO AT ANY SCALE (net flow above 0: money came in): no candle's worth to convert
            timed = None
        if timed and chain is None:
            return "%s is an amount over its candle's trading time averaged in a way no number converts exactly - compare it with a line, or with 0" % _ind.spoken(c["src"])
        if timed and "per" not in obj:
            return "a number compared with %s is an amount over a candle's trading time: say per which candle size (per 1 day, per 1 hour ...)" % _ind.spoken(c["src"])
        if timed and (not isinstance(obj["per"], str) or not _size_ok(obj["per"])):
            return "per is a candle size the calendar knows: %r" % (obj["per"],)
        if timed and any(k in c for k in ("take", "n", "since")):
            return "the highest / lowest of a stretch has no one candle's trading time - read %s at one moment to compare it with a number per a candle size" % _ind.spoken(c["src"])
        if timed is False and "per" in obj:
            return "%s is not an amount over its candle's trading time - its number takes no per" % _ind.spoken(c["src"])
    if line:
        bad = _side_bad(obj, act)
        if bad:
            return bad
        if not comparable(c["src"], obj["src"], chart):
            return "%s and %s do not measure the same thing - a line is compared only with a line it is comparable with (the same security's price; its volume; a level of its own kind)" % (_ind.spoken(c["src"]), _ind.spoken(obj["src"]))
        add = obj.get("add")
        if add is not None:
            if not isinstance(add, dict) or set(add) - {"k", "src", "last"} - set(READING) or not _num(add.get("k")) or not isinstance(add.get("src"), str):
                return "+ k x line is a number k and a line: %r" % (add,)
            bad = add_refused(obj["src"], add["src"], chart, act) or _side_bad(add, act)
            if bad:
                return bad
        if obj["src"] == c["src"] and add is None and _reading(obj) == _reading(c):
            return "%s against itself read the same way says nothing - read one side at another offset, or over a stretch" % _ind.spoken(c["src"])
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
    (two lines compared: comparable). Each line's execution is checked against the others by the engine (rule_strategy.lines_of: the law
    in execution.check_lines), which knows which lines have a level."""
    return _check(rule, chart, True)


def check_rows(rule, chart=None):
    """The rule's rows alone: each line's execution not asked yet (the editor asks what each line can take before it is chosen)."""
    return _check(rule, chart, False)




def universe_bad(u):
    """Why a rule's universe is not one (None: it is): {"kind": one of dataset_query.UNIVERSES, the treemap's} - its members as they stood at each decision -,
    {"list": [ids]} - the named securities, at least one - or {"lineages": a cluster grouping with a cadence, "avg": how a lifelong
    cluster's line averages its members (group_line.AVGS)} - every lifelong cluster of the clustering, each from its birth to its end
    (2026-11-02)."""
    import dataset_query as dq
    if isinstance(u, dict) and set(u) == {"lineages", "avg"}:
        import group_line as _gl
        import lineage as _ln
        try:
            _ln.check(u["lineages"])
            _gl.check_avg(u["avg"])
        except ValueError as ex:
            return "a universe of lifelong clusters: %s" % ex
        return None
    if not isinstance(u, dict) or set(u) not in ({"kind"}, {"list"}):
        return "a universe is {kind: one of %s}, {list: [names]} or {lineages: a clustering, avg: its averaging}: %r" % (", ".join(dq.UNIVERSES), u)
    if "kind" in u and u["kind"] not in dq.UNIVERSES:
        return "a universe the treemap has (%s): %r" % (", ".join(dq.UNIVERSES), u["kind"])
    if "list" in u and (not isinstance(u["list"], list) or not u["list"] or not all(isinstance(x, str) and x for x in u["list"])):
        return "a universe's list names at least one security: %r" % (u.get("list"),)
    return None


def board_bad(rule):
    """Why a rule's board is not one (None: it is): {"n": its SMA, "size": the candles its heights read, "d": the height gap worth twice the money, "reset": the candle size whose ends its shares are read at}, over a universe of names, with no rows and no slots (library/board.py)."""
    b, u = rule["board"], rule.get("universe")
    if not isinstance(b, dict) or set(b) != {"n", "size", "d", "reset"}:
        return "a board is its SMA n, its heights' candles, the height gap d worth twice the money and its reset: %r" % (b,)
    if not _whole(b["n"]) or b["n"] < 1:
        return "a board's SMA reads 1 candle or more: %r" % (b["n"],)
    if not _num(b["d"]) or b["d"] <= 0:
        return "a board's gap worth twice the money is above 0: %r" % (b["d"],)
    for k in ("size", "reset"):
        if b[k] is None or not _size_ok(b[k]):
            return "a board reads candles of a size the calendar knows: %r" % (b[k],)
    if u is None or "lineages" in u:
        return "a board holds the names of a universe or a list: %r" % (u,)
    if "slots" in rule or "unclear" in rule or rule.get("buy") or rule.get("sell"):
        return "a board has its heights alone: no buy or sell lines, no slots, no unclear minute"
    return universe_bad(u)


def _check(rule, chart, execs):
    if not isinstance(rule, dict) or set(rule) - {"buy", "sell", "unclear", "universe", "slots", "board", "holding"}:
        raise ValueError("a rule is its buy and sell lines, each stating its execution, the unclear minute where one can happen, the universe it trades and its slots - or its board, or its holding: %r" % (sorted(rule) if isinstance(rule, dict) else rule))
    if "holding" in rule:                                           # A HOLDING (library/holding.py): its set, grouping and legs; its buy and sell lines its entry and exit, checked below as any rule's
        import holding as _hd
        bad = _hd.bad(rule)
        if bad:
            raise ValueError(bad)
    if "board" in rule:
        bad = board_bad(rule)
        if bad:
            raise ValueError(bad)
        return rule
    if "universe" in rule:
        bad = universe_bad(rule["universe"])
        if bad:
            raise ValueError(bad)
        if not _whole(rule.get("slots")) or rule["slots"] < 1:            # THE FIXED SLOT: up to N names at once, 1/N of the book each - N typed, never assumed
            raise ValueError("a strategy over a universe holds up to N names, 1/N of its book each: slots (1 or more) is missing: %r" % (rule.get("slots"),))
    elif "slots" in rule and "holding" not in rule:                       # a holding's slots are its positions' (holding.bad)
        raise ValueError("slots belong to a strategy over a universe: this one trades this chart's security alone")
    if "unclear" in rule and rule["unclear"] not in ("hit", "missed"):
        raise ValueError("the unclear minute is hit or missed, got %r" % (rule["unclear"],))
    for part in ("buy", "sell"):
        lines = rule.get(part)
        if not isinstance(lines, list):
            raise ValueError("a rule's %s lines are a list: %r" % (part, lines))
        for ln in lines:
            if isinstance(ln, dict) and ("on" in ln or "if" in ln):
                raise ValueError("this strategy was written before the rules' vocabulary (2026-10-05) - remove it and add it again")
            if not isinstance(ln, dict) or set(ln) - {"when", "while", "exec", "act", "part"} or (ln.get("when") is None and not ln.get("while")):
                raise ValueError("bad line %r: a when, conditions, or both - with its execution" % (ln,))
            if ln.get("exec") not in EXECS and (execs or ln.get("exec") not in (None, "")):
                raise ValueError("each line states its execution (2026-10-17) - resting, next_open or at_close: %r" % (ln.get("exec"),))
            if "act" in ln and ln["act"] != ACTS[part][1]:
                raise ValueError("a %s line %s by saying nothing; the act it can say is %r (it %s) - got %r" % (part, ACT_WORDS[(part, ACTS[part][0], False)].split(" ")[0], ACTS[part][1], ACT_WORDS[(part, ACTS[part][1], False)], ln["act"]))
            act = act_of(part, ln)
            if "part" in ln and (act != "leave" or not _num(ln["part"]) or not 0 < ln["part"] <= 1):
                raise ValueError("a leaving line gives back a share of what is held, above 0 and at most 1 (none said: all that remains) - a line that enters takes the name's whole slot, no share: %r" % (ln.get("part"),))
            wh = ln.get("when")
            if wh is not None:
                bad = _clause_ok(wh, "when", False, chart, act)
                if bad:
                    raise ValueError(bad)
            swing_when = wh is not None and family(wh["src"]) == "swings"
            for c in ln.get("while") or []:
                if isinstance(c, dict) and "fact" in c:
                    if c["fact"] in ("held", "lost", "paid"):
                        raise ValueError(HELD_GONE)
                    ok = c["fact"] == "delay" and swing_when and c.get("op") in ("<=", ">=") and isinstance(c.get("r"), (int, float)) and not (set(c) - {"fact", "op", "r", "not"})
                    if not ok:
                        raise ValueError("bad fact %r (the moment's delay, only on a line whose when is a swing event: at least / at most a number of candles)" % (c,))
                else:
                    bad = _clause_ok(c, "while", True, chart, act)
                    if bad:
                        raise ValueError(bad)
    ins = entering(rule)
    if not ins:
        raise ValueError("a rule needs a line that enters: a buy line that buys, or a sell line that sells short")
    for side in ("buy", "sell"):
        other = "sell" if side == "buy" else "buy"
        if any(s_ == side for s_, _i in ins) and not any(act_of(other, ln) == "leave" for ln in rule[other]):
            raise ValueError(NO_WAY_OUT % (ACT_WORDS[(side, "enter", False)], other, ACT_WORDS[(other, "leave", False)].split(" all")[0]))
    if "holding" in rule and (any(s_ == "sell" for s_, _i in ins) or any(act_of("buy", ln) == "leave" for ln in rule["buy"])):
        raise ValueError("a holding's position is long: its sell lines leave and its buy lines enter - a line that sells short or buys back is no holding's yet")
    srcs = [s_ for s_ in rule_srcs(rule)]
    if any((book_line(s_) or "").startswith("group:") for s_ in srcs) and not any(_is_each(s_) for s_ in srcs):
        raise ValueError(GROUP_NOT_MEMBER)
    if "universe" in rule and any(_is_each(s_) for s_ in srcs):
        raise ValueError(MEMBER_OVER_COLLECTION)
    if any(_names_line(s_) for s_ in srcs) and not any(_is_each(s_) for s_ in srcs):
        raise ValueError(LINE_NOT_MEMBER)
    return rule


def _names_line(spec):
    """A row's line reading the cluster's own line through its key (basket_strategy.LINE: close~s<key>, at the chart's size or another)."""
    import basket_strategy as _bs
    return isinstance(spec, str) and ("~s" + _bs.LINE) in spec


def _is_each(spec):
    import indicators as _ind
    return isinstance(spec, str) and _ind.is_each(spec)


def rule_srcs(rule):
    """Every line a rule's rows read: each row's, its object's and the line added to it."""
    for side in ("buy", "sell"):
        for ln in rule.get(side) or []:
            for c in ([ln["when"]] if ln.get("when") is not None else []) + list(ln.get("while") or []):
                if "src" not in c:
                    continue
                yield c["src"]
                o = c.get("obj")
                if isinstance(o, dict) and "src" in o:
                    yield o["src"]
                    if isinstance(o.get("add"), dict) and "src" in o["add"]:
                        yield o["add"]["src"]


# ---------------------------------------------------------------- the spec ---
def decode(spec):
    """'rule:<base64url JSON>' -> the rule READ (checked): every line its rows read expanded and written one way (indicators.resolve), every number
    in its one form - so a key built from it is one text whoever wrote the rule, in whatever key order or number form. The page builds it from the
    strategy's editor."""
    if not spec.startswith("rule:"):
        raise ValueError("this is not a rule")
    return check(_read(_loaded(spec), expand=True))


def _loaded(spec):
    """A rule's JSON as it was written, parsed - A RULE IS KEPT TEXT, read through the language's door by its own places: every line its
    rows read (src, at any depth) with its subjects under their records' ids (dataset_query.owned_line), and its universe's list, each
    member a security (dataset_query.own_name). Nothing else in it is read as a security - a name it holds is kept as written."""
    import json
    try:
        rule = json.loads(text_of(spec))
    except Exception as e:
        raise ValueError(f"unreadable rule spec ({type(e).__name__})")
    return _owned(rule)


def _owned(x, key=None):
    import dataset_query as dq
    if isinstance(x, dict):
        return {k: ([dq.own_name(m) for m in v] if (key == "universe" and k == "list" and isinstance(v, list)) else _owned(v, k)) for k, v in x.items()}
    if isinstance(x, list):
        return [_owned(v, key) for v in x]
    if key == "src" and isinstance(x, str):
        return dq.owned_line(x)
    return x


def _read(x, expand):
    """THE RULE READ: every line its rows read (src, at any depth) written one way - its saved lines expanded (expand: what a key is made from) or
    kept as their names (the store at rest) - and every number in its one form."""
    import indicators as _ind
    if isinstance(x, list):
        return [_read(v, expand) for v in x]
    if isinstance(x, dict):
        return {k: ((_ind.resolve(v) if expand else _ind.written(v)) if (k == "src" and isinstance(v, str)) else _read(v, expand)) for k, v in x.items()}
    if isinstance(x, float) and x.is_integer():
        return int(x)
    return x


def text_of(spec):
    """A rule's spec, its rows' JSON as it was written: 'rule:<base64url>[~suffix]' -> the text."""
    import base64
    raw = spec.partition("~")[0][5:]
    try:
        return base64.urlsafe_b64decode(raw + "=" * (-len(raw) % 4)).decode("utf-8")
    except Exception as e:
        raise ValueError(f"unreadable rule spec ({type(e).__name__})")


def encode(rule):
    """A rule's one text: its JSON with its keys in order and no space, every number in its one form (indicators.number_text's rule: an integral
    one an integer), base64url - whatever wrote the rule, one rule is one string."""
    import base64, json
    return "rule:" + base64.urlsafe_b64encode(json.dumps(_numbers(rule), separators=(",", ":"), sort_keys=True).encode("utf-8")).decode("ascii").rstrip("=")


def _numbers(x):
    """A rule's numbers each in its one form: an integral float an integer (5.0 is 5), the rest as they are."""
    if isinstance(x, list):
        return [_numbers(v) for v in x]
    if isinstance(x, dict):
        return {k: _numbers(v) for k, v in x.items()}
    if isinstance(x, float) and x.is_integer():
        return int(x)
    return x


def written(spec):
    """THE WRITER WRITES EVERY FACT ONE WAY - a rule's text at rest (a saved strategy's): its rows with every line written one way and its saved
    lines kept as their names, its numbers in their one form, its JSON one string (encode), a cost suffix in its writer's text. The page's JSON and
    ours, read, are written one way."""
    return _with_suffix(spec, encode(_read(_loaded(spec), expand=False)))


def _with_suffix(spec, text):
    """A rule's text and its cost model (~c, the only tag a rule carries, read by indicators.tag) in its writer's text."""
    import indicators as _ind
    head, c = _ind.tag(spec, "c")
    if "~" in head:
        raise ValueError("a rule's spec carries a cost model (~c) beside it, nothing else: %s" % head[head.index("~"):])
    if c is None:
        return text
    import costs as _costs
    return text + "~c" + _costs.text(_costs.parse(c))


def _named_rows(x):
    """A rule with every line its rows name expanded (indicators.resolve): nothing under decode ever reads a saved line's name."""
    return _read(x, expand=True)


def resolved(spec):
    """A RULE NAMES SAVED LINES AS LINES DO (2026-11-04): its spec with every line its rows name expanded - the string its runs, its books and
    their kept files are found by, so a changed definition is another run - and written one way: the page's JSON and ours, in any key order or
    number form, read to one rule, are one string and one key."""
    return _with_suffix(spec, encode(_read(_loaded(spec), expand=True)))


def _short(x, first):
    """A LINE IN THE FEWEST WORDS ITS PANE NEEDS (a pane's words must not repeat 'SPDN's close at 1 day candles / SPY's close at 1 day candles'):
    a ratio of two closes by their tickers ('SPDN \u00f7 SPY'), a machine over the pane's first line as its own ('its SMA 50'), a machine over
    a line said shorter by its own word and that line's short words ('ln(SPY \u00f7 SPDN)'), any other line its spoken words. The long form stays the
    line's words, under the cursor."""
    import indicators as _ind
    n = _ind._parse(_ind._named(x))                            # the line by its structure: a separator inside a fact's parentheses is the fact's own (a lifelong rank is never cut at its inner ratio)
    if n.sep is None and n.inner is not None and n.tk is None and n.size is None:
        if n.inner == first:
            return "its " + _ind.spoken(x).split(" of ")[0]
        inner = _short(n.inner, first)
        if inner != _ind.spoken(n.inner):
            return _ind.spoken(x).split(" of ")[0] + "(" + inner + ")"
    if n.sep == "~/~":
        got = [_ind.split_source(side) for side in (n.a, n.b)]
        if all(base == "close" and tk for base, tk, _res in got):
            return " \u00f7 ".join(tk.split("@")[0] for _b, tk, _r in got)
    return _ind.spoken(x)


def reads(rule):
    """WHAT A RULE READS, ONE COMPARISON A UNIT (a strategy shows what it read, a complicated one broken down into
    simpler indicators): every row of every line as the comparison it makes - its line
    and the line or number it is compared with - rows comparing the same two things one unit, in the order first read: [{"lines": [the specs a
    chart draws, the row's line first], "words": [each line in words], "short": [each in the fewest words its pane needs (_short)], "refs": [the numbers it is compared with, in the line's own units],
    "price": every line is the traded security's own price (it belongs on its price), "rows": [{"side": "buy" | "sell", "said": the row in
    words, "rel": the word against the unit's first line ('is below': the first line is below the second), "obj": its number in words or ""}]}]. A line of the book (the position's, a trade's) has no line on a chart: its row is said, nothing drawn; a rule's own facts (a
    swing event's delay) compare nothing. Derived from the rule alone, so what a strategy shows cannot be other than what it reads."""
    import exchange_time as XT
    import indicators as _ind
    units, at = [], {}
    for side in ("buy", "sell"):
        for ln in rule.get(side) or []:
            rows = ([("when", ln["when"])] if ln.get("when") is not None else []) + [("while", c) for c in ln.get("while") or [] if isinstance(c, dict) and "fact" not in c]
            for part, c in rows:
                a = c["src"]
                o = c.get("obj") if isinstance(c.get("obj"), dict) else None
                b = o["src"] if o is not None and isinstance(o.get("src"), str) else None
                n = o["num"] if o is not None and _num(o.get("num")) else None
                key = frozenset((a, b)) if b is not None else (a,)
                u = at.get(key)
                if u is None:
                    drawn = [x for x in (a, b) if x is not None and book_line(x) is None]
                    u = at[key] = {"lines": drawn, "words": [_ind.spoken(x) for x in drawn], "short": [_short(x, drawn[0]) for x in drawn], "refs": [], "price": bool(drawn) and all(_ind.securities(x) == {None} and comparable(x, "close") for x in drawn), "rows": []}
                    units.append(u)
                if n is not None and "per" not in o and n not in u["refs"]:
                    u["refs"].append(n)                                   # a number per a candle size is in other units than the line's: said, not drawn
                w = (WORDS.get(family(a)) or {}).get(part, {}).get(c["what"], (c["what"], None))[0]
                flip = {"above": "below", "below": "above", "cross_up": "cross_down", "cross_down": "cross_up"}
                rel_what = flip.get(c["what"], c["what"]) if (b is not None and u["lines"] and a != u["lines"][0]) else c["what"]   # the row read the other way round: the first line's word
                rel = (WORDS.get(family(a)) or {}).get(part, {}).get(rel_what, (rel_what, None))[0]
                if b is not None:
                    obj = _ind.spoken(b) + (" %d back" % -o["offset"] if o.get("offset") else "") + (" + %g × %s" % (o["add"]["k"], _ind.spoken(o["add"]["src"])) if isinstance(o.get("add"), dict) else "")
                elif n is not None:
                    obj = "%g" % n + (" per %s candle" % XT.words(o["per"]) if o.get("per") else "")
                else:
                    obj = ""
                u["rows"].append({"side": side, "said": ("not " if c.get("not") else "") + " ".join(x for x in (_ind.spoken(a), w, obj) if x),
                                  "rel": ("not " if c.get("not") else "") + (rel[3:] if rel.startswith("is ") else rel), "obj": obj if b is None else ""})
    return units


# ---------------------------------------------------------------- the rigs ---
def _selftest():
    fails = []

    def chk(name, cond, got=""):
        print(("PASS  " if cond else "FAIL  ") + name + ("" if cond else "  got " + str(got)))
        if not cond:
            fails.append(name)
    SW = "swings:10"
    X = lambda r: {**r, **{s_: [dict(ln, exec=ln.get("exec", "next_open")) if isinstance(ln, dict) and "on" not in ln else ln for ln in r[s_]] for s_ in ("buy", "sell") if s_ in r}}   # each line stating its execution (the rigs' rules are about their words)
    up, dn = ({"when": {"src": SW, "what": e}, "exec": "next_open"} for e in ("upturn", "downturn"))
    turn = {"buy": [up], "sell": [dn]}
    sp_ = encode(turn)
    chk("the spec round-trips through base64url", decode(sp_) == turn, sp_)
    chk("each indicator's family read off its spec: swings, macd, a line (an average, a level, a ratio, the candle's parts, a change, the position's); one that speaks none; a spec with no parameters (wiggle) and one on another source",
        [family(s) for s in ("swingscl:10", "macd:12,26,9", "sma:200", "rsi:14", "rangepct:21~/~wiggle", "boll:20,2", "wiggle", "wiggle~sSPY@2018-01-02/1W", "sma:20~sSPY@2018-01-02/1W", "high", "volume~sQQQ/1D", "sma:50~s/1D~d", "position:entry", "position:sold", "position:held~s/1D", "trade:gain")]
        == ["swings", "macd", "line", "line", "line", None, "line", "line", "line", "line", "line", "line", "line", "line", "line", "line"])
    v = vocabulary("macd:12,26,9")
    chk("the vocabulary of MACD: its whens and whiles with their words; an indicator with none gets none",
        v["family"] == "macd" and ["cross_up_signal", "line crosses above the signal", None] in v["when"] and ["above_signal", "line is above the signal", None] in v["while"] and vocabulary("boll:20,2") is None, v)
    chk("no family says rising / falling or the price, and no word says by (2026-10-17: + k x line says it); every line speaks one list - crosses, above / below a number or a line; swings have their two states",
        not any(w in ("rising", "falling", "hist_rising", "hist_falling", "above_by", "below_by") or w.startswith("price_") for f_ in WORDS.values() for part_ in f_.values() for w in part_)
        and vocabulary("sma:200") == vocabulary("rsi:14") == vocabulary("high") == vocabulary("position:entry")
        and vocabulary("sma:200")["while"] == [["above", "is above", "number|line"], ["below", "is below", "number|line"]]
        and vocabulary("rsi:14")["when"] == [["cross_up", "crosses above", "number|line"], ["cross_down", "crosses below", "number|line"]]
        and [w[0] for w in vocabulary(SW)["while"]] == ["up_swing", "down_swing"])
    A, S1, S2 = "AAPL@2018-01-02", "~sSPY@2018-01-02/1W", "~sSPY@2018-01-02"
    pairs = [("ema:50", "sma:200", A, True), ("ema:50", "ema:20~s/1W", A, True), ("ema:50", "ema:20" + S1, A, False), ("ema:50", "ema:20" + S1, "SPY@2018-01-02", True),
             ("ema:50" + S2, "sma:200" + S1, A, True), ("rsi:14", "rsi:28", A, True), ("rsi:14", "rsi:14" + S1, A, True), ("rsi:14", "adx:14", A, False),
             ("atr:14", "atr:28", A, True), ("atr:14", "atr:14" + S1, A, False), ("ema:50", "rsi:14", A, False), ("ema:50", "ema:50", A, True),
             ("rangepct:21~/~wiggle", "rangepct:63~/~wiggle", A, True), ("rangepct:21~/~wiggle", "rangepct:21~/~wiggle", A, True),   # a ratio measures what its sides measure (2026-10-20): two range-over-wiggle ratios are one kind, as RSI 14 with RSI 28
             ("close~sXLE@2018-01-02/1D~/~close~sQQQ@2018-01-02/1D", "sma:50(close~sXLE@2018-01-02/1D~/~close~sQQQ@2018-01-02/1D)", A, True),   # A RATIO OF TWO SOURCES with its own average
             ("close~sXLE@2018-01-02/1D~/~close~sQQQ@2018-01-02/1D", "close~sSPY@2018-01-02/1D~/~close~sQQQ@2018-01-02/1D", A, False),   # ... never with a ratio of other things
             ("close~sXLE@2018-01-02/1D~/~close~sQQQ@2018-01-02/1D", "close", A, False), ("close~/~sma:20", "sma:50(close~/~sma:20)", A, True), ("macd:12,26,9", "macd:5,35,5", A, False),
             ("macd:12,26,9", "macd:12,26,9", A, False), ("ema:50", "ema:20" + S1, None, True),
             ("close", "high", A, True), ("close", "sma:200", A, True), ("high~s/1D", "close~s/1W", A, True), ("close" + S2, "sma:200" + S2, A, True), ("close", "sma:200" + S2, A, False),
             ("volume", "volume~s/1D", A, True), ("volume", "sma:20(volume)", A, True), ("volume", "close", A, False), ("dollars", "sma:20(dollars)", A, True), ("dollars", "volume", A, False),
             ("atr:14", "sma:20(atr:14)", A, True), ("atr:14", "close", A, False), ("sma:50~d", "sma:200", A, False), ("sma:50~d", "sma:200~d", A, True), ("close~d", "sma:50~d", A, True),
             ("close", "position:entry", A, True), ("close" + S2, "position:entry", A, False), ("position:sold", "close", A, False), ("atr:14", "position:entry", A, False)]
    got = [comparable(a, b, ch) for a, b, ch, _ in pairs]
    chk("comparable: the price of one security - its candle's open, high, low, close, its averages and the position's entry price, at any candle size (SPY's with SPY's, and on SPY's own chart a line with no source is SPY's); its volume with its volume; dollar volume with dollar volume; a level with its own kind on any security (RSI 14 with SPY's weekly RSI), the ATR only on its own security (and with its own average); a change with the change of the same thing; a line with itself (read at another offset) - a ratio too; never a price with a level or a volume, a change with a price, two MACDs, the ATR with the entry price, the share sold with a price; with the chart not known a line with no source may be any security's",
        got == [x[3] for x in pairs], [(a, b, g) for (a, b, _c, w), g in zip(pairs, got) if g != w])
    upairs = [("position:entry", "atr:14", A, True), ("close", "atr:14~s/1D", A, True), ("close", "atr:14" + S2, A, False), ("volume", "volume", A, True), ("volume", "sma:30(volume)", A, True),
              ("close", "volume", A, False), ("rsi:14", "rsi:28", A, True), ("rsi:14", "atr:14", A, False), ("sma:20", "sma:20~d", A, True), ("position:sold", "close", A, False), ("rangepct:21~/~wiggle", "close", A, False)]
    ugot = [same_units(a, b, ch) for a, b, ch, _ in upairs]
    chk("UNITS (+ k x line, 2026-10-17): a price adds a distance in that price - the ATR, on the same security - and a change of a price; a volume adds a volume, an RSI an RSI; never a price and a volume, an RSI and the ATR, the share sold and a price, a ratio",
        ugot == [x[3] for x in upairs], [(a, b, g) for (a, b, _c, w), g in zip(upairs, ugot) if g != w])
    apairs = [("low", "position:entry", "leave", None), ("low", "position:entry", "enter", "an entry is decided while nothing is held"), ("position:entry", "position:entry", "leave", None),
              ("close", "volume", "leave", "is not counted in"), ("high", "macd:12,26,9", "leave", "is not a line that can be added"), ("position:value", "position:value", "leave", None), ("close", "position:value", "leave", "is not counted in")]
    aw = [add_refused(o_, a_, A, act_) for o_, a_, act_, _w in apairs]
    ac = [_clause_ok({"src": "close" if act_ == "enter" or o_ != "position:value" else "position:value", "what": "below", "obj": {"src": o_, "add": {"k": -0.075, "src": a_}}}, "while", True, A, act_) for o_, a_, act_, _w in apairs]
    chk("THE ADD HAS ONE ANSWER (rules.add_refused, the editor's menu and the check both ask it): the entry price adds to a price in a leaving line - the low below the entry price "
        "+ -0.075 x the entry price - and never in an entering one; a price never adds a volume, and MACD is no line to add; the position's value adds its value, a price never; the check refuses in the same words",
        all((w is None and g is None) or (w is not None and g is not None and w in g) for (_o, _a, _c, w), g in zip(apairs, aw)) and all(g == c_ or (g is None and c_ is None) for g, c_ in zip(aw, ac)), list(zip(aw, ac)))
    two = X({"buy": [{"when": {"src": "ema:50", "what": "cross_up", "obj": {"src": "sma:200"}}, "while": [{"src": "rsi:14", "what": "above", "obj": {"src": "rsi:28"}}]}],
             "sell": [{"when": {"src": "ema:50", "what": "cross_down", "obj": {"src": "sma:200"}}}]})
    chk("a rule comparing lines is accepted: EMA 50 crossing above SMA 200 while RSI 14 is above RSI 28", check(two, A) is two)
    loud2 = []
    for rr, ch in ((X({"buy": [{"when": {"src": "ema:50", "what": "cross_up", "obj": {"src": "rsi:14"}}}], "sell": [dn]}), A),
                   (X({"buy": [{"when": {"src": "ema:50", "what": "cross_up", "obj": {"src": "ema:20" + S1}}}], "sell": [dn]}), A),
                   (X({"buy": [{"when": {"src": "ema:50", "what": "cross_up"}}], "sell": [dn]}), A),
                   (X({"buy": [{"when": {"src": "rsi:14", "what": "cross_up", "obj": {"src": "rsi:28", "num": 3}}}], "sell": [dn]}), A)):
        try:
            check(rr, ch)
        except ValueError as e:
            loud2.append(str(e))
    chk("loud: a price line against a level; against another security's price; a cross given nothing; an object with both a line and a number - each an error naming why",
        len(loud2) == 4 and "do not measure the same thing" in loud2[0] and "do not measure the same thing" in loud2[1], loud2)
    # THE CHART'S OWN LINES AND AN AVERAGE OF A LINE (2026-10-15)
    def _refused(f):
        try:
            f()
        except ValueError:
            return True
        return False
    gt = [group_take(x) for x in ("close", "sma:50", "ret:21", "close~%~sma:50", "sum:21(flow)", "flow", "sma:20(dollars)", "volume", "dollars~d", "ibs", "cmf:20", "dollars~/~sma:50(dollars)", "rsi:14")]
    chk("HOW A GROUP TAKES A LINE (2026-11-02): from prices alone the group's own line (the close, an SMA, a return, a distance of prices, RSI); from whole candles its members' - an amount summed (net flow, the money flow, an SMA of dollars, volume, a change of dollars), a rate averaged (IBS, money flow, a ratio of dollars); the ATR refused (a price's level)",
        gt == ["line", "line", "line", "line", "sum", "sum", "sum", "sum", "sum", "mean", "mean", "mean", "line"] and _refused(lambda: group_take("atr:14")), gt)
    ms = [measures(x, A) for x in ("close", "volume", "dollars", "sma:20(volume)", "sma:20(dollars)", "sma:20(atr:14)", "ema:9(sma:20(volume))", "sma:9(macd:12,26,9:hist)", "rsi:14(volume)", "low~sQQQ/1D", "high~d", "position:entry", "position:sold", "position:held~s/1D", "trade:gain")]
    chk("what each line measures - the candle's parts (a price, shares, dollars on any security), an average its source (volume on its security, dollars on any, ATR on its security, nested through), a MACD line nothing, an RSI is RSI, another ticker's low its price, a change of the high the change of the price, the entry price the chart's price, the share sold, the candles held and the last trade's gain each its own kind",
        ms == [("price", A), ("volume", A), ("dollars",), ("volume", A), ("dollars",), ("atr", A), ("volume", A), None, ("rsi",), ("price", "QQQ"), ("change of price", A), ("price", A), ("sold",), ("held",), ("gain",)], ms)
    fl_ = [measures("flow", A), units("flow", A), measures("sum:21(flow)", A), per_chain("flow", A), per_chain("sma:5(flow)", A), family("flow"), comparable("flow", "sum:5(flow)", A), comparable("flow", "dollars", A)]
    chk("THE CANDLE'S FACTS ARE WHAT THE MARKET REPORTS FOR IT, THE SIX: open, high, low, close, volume, dollar volume, each with its words and its pane; THE MONEY FLOW IS AN INDICATOR, computed from them: an amount of dollars as before - "
        "measured and counted in dollars, a sum of it its dollars per n candles (its declaration, TOTAL), its candle's own amount (an SMA of it converts through), a line comparable with dollars",
        list(CANDLE_PARTS) == ["open", "high", "low", "close", "volume", "dollars"] and all(v in ("price", "vol") and __import__("indicators").WORDS[k] for k, v in CANDLE_PARTS.items()) and "flow" in __import__("indicators").REGISTRY
        and fl_ == [("dollars",), ("dollars",), ("dollars", None, (PER, 21)), (True, []), (True, ["sma:5"]), "line", False, True], (list(CANDLE_PARTS), fl_))
    base_ok, base_bad = [], []
    for rr in (X({"buy": [{"when": {"src": "dollars", "what": "cross_up", "obj": {"num": 50, "per": "1D"}}, "while": [{"src": "sma:20(dollars)", "what": "above", "obj": {"num": 50, "per": "1h"}}]}], "sell": [dn]}),
               X({"buy": [{"when": {"src": "volume", "what": "cross_up", "obj": {"src": "sma:20(volume)"}}, "while": [{"src": "sma:20(dollars)", "what": "above", "obj": {"src": "sma:50(dollars)"}}]}], "sell": [dn]}),
               X({"buy": [{"when": {"src": "close", "what": "cross_up", "obj": {"src": "sma:20"}}}], "sell": [{"when": {"src": "sma:20", "what": "cross_up", "obj": {"src": "close"}}}]})):
        try:
            base_ok.append(check(rr, A) is rr)
        except ValueError as e:
            base_ok.append(str(e))
    for rr in (X({"buy": [{"when": {"src": "sma:20(volume)", "what": "cross_up", "obj": {"src": "sma:20"}}}], "sell": [dn]}),
               X({"buy": [{"when": {"src": "volume", "what": "cross_up", "obj": {"src": "close"}}}], "sell": [dn]})):
        try:
            check(rr, A)
        except ValueError as e:
            base_bad.append(str(e))
    chk("rules on the candle's lines: dollar volume crossing above $50M while its SMA 20 is above $50M (a floor); the volume crossing above its SMA 20 while SMA 20 of "
        "dollar volume is above SMA 50 of dollar volume; the close crossing above SMA 20 and SMA 20 crossing above the close - accepted. Refused by name: an average of "
        "volume against an average of price, the volume against the close",
        base_ok == [True, True, True] and len(base_bad) == 2 and all("do not measure the same thing" in b for b in base_bad), (base_ok, base_bad))
    # THE ATR BREAKOUT, A WHOLE STRATEGY: every line its execution, the target selling half, at entry, + k x line
    art = {"buy": [{"exec": "next_open", "while": [{"src": "close~s/1D", "what": "above", "obj": {"src": "sma:200~s/1D"}},
                                                   {"src": "sma:200~s/1D", "what": "above", "obj": {"src": "sma:200~s/1D", "offset": -1}},
                                                   {"src": "atr:14~s/1D", "offset": -1, "what": "below", "obj": {"src": "sma:20(atr:14)~s/1D"}},
                                                   {"src": "close~s/1D", "what": "above", "obj": {"src": "high~s/1D", "take": "highest", "n": 5, "offset": -1}},
                                                   {"src": "volume~s/1D", "what": "above", "obj": {"src": "volume~s/1D", "offset": -1, "add": {"k": 0.15, "src": "volume~s/1D", "offset": -1}}},
                                                   {"src": "sma:30(volume)~s/1D", "what": "above", "obj": {"num": 0.5, "per": "1D"}}]}],
           "sell": [{"exec": "next_open", "while": [{"src": "close~s/1D", "what": "below", "obj": {"src": "position:entry", "add": {"k": -1.5, "src": "atr:14~s/1D", "at": "entry"}}}]},
                    {"exec": "resting", "part": 0.5, "while": [{"src": "high~s/1D", "what": "above", "obj": {"src": "position:entry", "add": {"k": 2.25, "src": "atr:14~s/1D", "at": "entry"}}},
                                                               {"src": "position:sold", "what": "above", "obj": {"num": 0}, "not": True}]},
                    {"exec": "next_open", "while": [{"src": "close~s/1D", "what": "below", "obj": {"src": "sma:10~s/1D"}}, {"src": "position:sold", "what": "above", "obj": {"num": 0}}]}]}
    chk("THE ATR BREAKOUT, A WHOLE STRATEGY, is accepted: its entry (the close above the highest high of the last 5 ending 1 back; the volume above itself 1 back + 0.15 x itself 1 back), the stop (the close below the entry price + -1.5 x the "
        "ATR at entry, at the next open), the target selling half (the high above the entry price + 2.25 x the ATR at entry, resting, while nothing is sold yet), the "
        "rest (the close below SMA 10 once some is sold)", check(art, A) is art)
    off_bad = []
    for side_, c_ in (("buy", {"src": "close", "offset": 1, "what": "above", "obj": {"num": 1}}),
                      ("buy", {"src": "close", "what": "above", "obj": {"src": "high", "offset": 2}}),
                      ("buy", {"src": "close", "take": "highest", "n": 1, "what": "above", "obj": {"num": 1}}),
                      ("buy", {"src": "close", "offset": -1.5, "what": "above", "obj": {"num": 1}}),
                      ("buy", {"src": "sma:200", "what": "above", "obj": {"src": "sma:200"}}),
                      ("buy", {"src": SW, "offset": -1, "what": "up_swing"}),
                      ("buy", {"src": "close", "what": "above", "obj": {"num": 1, "offset": -1}}),
                      ("buy", {"src": "atr:14", "at": "entry", "what": "above", "obj": {"num": 1}}),
                      ("buy", {"src": "close", "what": "above", "obj": {"src": "position:entry"}}),
                      ("sell", {"src": "atr:14", "at": "entry", "offset": -1, "what": "above", "obj": {"num": 1}}),
                      ("sell", {"src": "atr:14", "at": "when", "what": "above", "obj": {"num": 1}}),
                      ("sell", {"src": "position:entry", "offset": -1, "what": "above", "obj": {"num": 1}}),
                      ("sell", {"src": "close", "what": "above", "obj": {"src": "position:entry", "add": {"k": 1, "src": "volume"}}}),
                      ("sell", {"src": "close", "what": "above", "obj": {"src": "position:entry", "add": {"k": "x", "src": "atr:14"}}}),
                      ("sell", {"src": "close", "what": "above", "obj": {"src": "position:entry", "add": {"k": 1, "src": "atr:14", "last": 2}}}),
                      ("sell", {"src": "close", "what": "above", "obj": {"src": "high", "add": {"k": 1, "src": "macd:12,26,9"}}}),
                      ("buy", {"src": "close", "what": "above", "obj": {"src": "high", "offset": -1, "last": 5}}),
                      ("buy", {"src": "close", "what": "above", "obj": {"src": "high", "n": 5}}),
                      ("buy", {"src": "close", "what": "above", "obj": {"src": "high", "take": "highest"}}),
                      ("buy", {"src": "close", "what": "above", "obj": {"src": "high", "take": "highest", "n": 5, "since": "entry"}}),
                      ("buy", {"src": "close", "what": "above", "obj": {"src": "high", "take": "middle", "n": 5}}),
                      ("buy", {"src": "close", "what": "above", "obj": {"src": "high", "take": "highest", "since": "entry"}}),
                      ("buy", {"src": "macd:12,26,9", "take": "highest", "n": 3, "what": "above_signal"}),
                      ("buyw", {"src": "close", "what": "cross_up", "obj": {"src": "open"}, "each": 3}),
                      ("buy", {"src": "close", "what": "below", "obj": {"src": "open"}, "each": 1}),
                      ("sell", {"src": "position:held", "what": "above", "obj": {"num": 3}, "each": 2}),
                      ("buy", {"src": "position:held", "what": "above", "obj": {"num": 3}}),
                      ("sell", {"src": "position:held~s/1parsec", "what": "above", "obj": {"num": 3}}),
                      ("sell", {"src": "trade:gain~s/1D", "what": "above", "obj": {"num": 0}}),
                      ("sell", {"src": "close", "what": "above", "obj": {"src": "close", "take": "highest", "n": 3}, "take": "highest", "n": 3})):
        try:
            check(X({"buy": [{"when": c_}] if side_ == "buyw" else [{"while": [c_]}] if side_ == "buy" else [up], "sell": [{"while": [c_]}] if side_ == "sell" else [dn]}), A)
        except ValueError as e:
            off_bad.append(str(e))
    chk("refused by name: an offset ahead (the subject's, the object's) or not a whole number; a stretch of 1; a line against itself read the same way; an offset on swings; an "
        "offset on a number; at entry or the position in a line that enters; at entry beside an offset; a moment that is not entry; an offset on the position's line; + k x a "
        "line in other units, k not a number, an added line over 'last'; MACD added; 'last' (replaced, 2026-10-18); a stretch without its highest / lowest; a highest without its "
        "stretch, or with both; a reading that is neither; since entry in a line that enters; MACD's highest; each on a moment, each of 1, each on the book's line; the candles held in a line that "
        "enters, on a size the calendar does not know; the last trade on a size; a line against itself read the same way over a stretch",
        len(off_bad) == 30 and "an offset is 0" in off_bad[0] and "an offset is 0" in off_bad[1] and "2 or more" in off_bad[2] and "says nothing" in off_bad[4]
        and "no offset, no at entry" in off_bad[5] and "an entry is decided while nothing is held" in off_bad[7] and "an entry is decided while nothing is held" in off_bad[8]
        and "not counted in" in off_bad[12] and "'last' was replaced" in off_bad[14] and "'last' was replaced" in off_bad[16] and "say which" in off_bad[17]
        and "one of them" in off_bad[18] and "one of them" in off_bad[19] and "highest or its lowest, got" in off_bad[20] and "since entry: a leaving line's" in off_bad[21]
        and "candle by candle" in off_bad[22] and "a moment is true on one candle" in off_bad[23] and "2 or more" in off_bad[24] and "stand as they are" in off_bad[25]
        and "a leaving line's" in off_bad[26] and "speaks no words" in off_bad[27] and "only the candles held may name" in off_bad[28] and "says nothing" in off_bad[29], off_bad)
    # THE TWO IDEAS (2026-10-18): a side at one moment or the highest / lowest over a stretch; a row on each of its last n candles; the book's lines
    two_ok = X({"buy": [{"while": [{"src": "close~s/1D", "what": "below", "obj": {"src": "open~s/1D"}, "each": 3},
                                   {"src": "close~s/1D", "what": "above", "obj": {"src": "close~s/1D", "take": "highest", "n": 252, "offset": -1}},
                                   {"src": "trade:gain", "what": "above", "obj": {"num": 0}, "not": True}]}],
                "sell": [{"while": [{"src": "close~s/1D", "what": "below", "obj": {"src": "high~s/1D", "take": "highest", "since": "entry", "add": {"k": -2.5, "src": "atr:14~s/1D", "at": "entry"}}}]},
                         {"while": [{"src": "position:held~s/1D", "what": "below", "obj": {"num": 10}, "not": True}]},
                         {"while": [{"src": "low~s/1D", "take": "lowest", "n": 3, "what": "below", "obj": {"src": "position:entry"}}]}]})
    chk("THE TWO IDEAS accepted: three red candles as one row on each of the last 3; the close above the highest close of the last 252 ending 1 back; not the last trade's gain "
        "above 0; the trailing stop - the close below the highest high since entry + -2.5 x the ATR at entry; held at least 10 candles of 1 day (not below 10); the lowest low of "
        "the last 3 below the entry price", check(two_ok, A) is two_ok)
    gone = []
    for rr in (X({"buy": [{"while": [{"src": "close", "what": "above", "obj": {"num": 1}}]}], "sell": [{"while": [{"fact": "held", "op": ">=", "r": 10}]}]}),
               X({"buy": [{"while": [{"fact": "lost"}]}], "sell": [dn]}), X({"buy": [{"while": [{"fact": "paid", "not": True}]}], "sell": [dn]})):
        try:
            check(rr)
        except ValueError as e:
            gone.append(str(e))
    chk("the position-held and last-trade rows are lines now: each refused by name, to add again", len(gone) == 3 and all("are lines now" in g for g in gone), gone)
    # A NUMBER PER A CANDLE SIZE (2026-10-18)
    zero_ = {"buy": [{"while": [{"src": "sum:21(flow)", "what": "above", "obj": {"num": 0}}], "exec": "next_open"}], "sell": [{"while": [{"src": "sum:21(flow)", "what": "below", "obj": {"num": 0}}], "exec": "next_open"}]}
    five_ = {"buy": [{"while": [{"src": "sum:21(flow)", "what": "above", "obj": {"num": 5}}], "exec": "next_open"}], "sell": zero_["sell"]}
    bad_five = None
    try:
        check_rows(five_, A)
    except ValueError as e_:
        bad_five = str(e_)
    good_zero = True
    try:
        check_rows(zero_, A)
    except ValueError as e_:
        good_zero = str(e_)
    chk("ZERO IS THE SIGN OF A SIGNED AMOUNT: net flow above and below 0 stands, no candle size asked; above 5 refused in the words it has", good_zero is True and bool(bad_five) and "no number converts" in bad_five, (good_zero, bad_five))
    chains = [per_chain(x, A) for x in ("volume", "dollars~s/1D", "sma:30(volume)", "ema:9(sma:20(dollars))", "close~d", "sma:50~d", "kama:10(volume)", "vwema:20(volume)", "close", "rsi:14", "atr:14", "position:held", "volume~d")]
    chk("which lines are an amount over their candle's trading time, and the averages a number converts through: volume and dollar volume as they are, SMA 30 of volume, EMA 9 of SMA 20 of dollar volume (innermost first), a change of the close, a change of SMA 50 (its change the candle's), a change of volume; an adaptive or weighted average of volume converts no number; a price, a level, the ATR, the candles held are no amount",
        chains == [(True, []), (True, []), (True, ["sma:30"]), (True, ["sma:20", "ema:9"]), (True, []), (True, ["sma:50"]), (True, None), (True, None), (False, None), (False, None), (False, None), (False, None), (True, [])], chains)
    per_bad = []
    for side_, c_ in (("buy", {"src": "sma:30(volume)", "what": "above", "obj": {"num": 0.5}}),
                      ("buy", {"src": "volume", "what": "above", "obj": {"num": 0.5, "per": "1parsec"}}),
                      ("buy", {"src": "volume", "what": "above", "obj": {"num": 0.5, "per": None}}),
                      ("buy", {"src": "volume", "take": "highest", "n": 5, "what": "above", "obj": {"num": 0.5, "per": "1D"}}),
                      ("buy", {"src": "close", "what": "above", "obj": {"num": 5, "per": "1D"}}),
                      ("buy", {"src": "kama:10(volume)", "what": "above", "obj": {"num": 0.5, "per": "1D"}}),
                      ("sell", {"src": "position:held", "what": "above", "obj": {"num": 3, "per": "1D"}})):
        try:
            check(X({"buy": [{"while": [c_]}] if side_ == "buy" else [up], "sell": [{"while": [c_]}] if side_ == "sell" else [dn]}), A)
        except ValueError as e:
            per_bad.append(str(e))
    per_ok = X({"buy": [{"when": {"src": "volume~s/1h", "what": "cross_up", "obj": {"num": 0.1, "per": "15m"}}, "while": [{"src": "sma:30(volume)", "what": "above", "obj": {"num": 0.5, "per": "1D"}, "each": 2}]}], "sell": [dn]})
    chk("A NUMBER PER A CANDLE SIZE: SMA 30 of volume above 0.5 per 1-day candle on each of the last 2, the hourly volume crossing 0.1 per 15-minute candle - accepted; "
        "refused by name: an amount's number with no per, a per of no size, of none, over a stretch's highest; a price's number with a per; an adaptive average of volume against "
        "a number; the candles held with a per", check(per_ok, A) is per_ok and len(per_bad) == 7 and "say per which candle size" in per_bad[0] and "per is a candle size" in per_bad[1]
        and "per is a candle size" in per_bad[2] and "no one candle's trading time" in per_bad[3] and "takes no per" in per_bad[4] and "no number converts exactly" in per_bad[5]
        and "takes no per" in per_bad[6], per_bad)
    good = X({"buy": [{"when": {"src": "macd:12,26,9", "what": "cross_up_signal"}, "while": [{"src": "close", "what": "above", "obj": {"src": "sma:200"}}, {"src": "rsi:14", "what": "below", "obj": {"num": 70}, "not": True}]},
                      {"while": [{"src": SW, "what": "up_swing"}, {"src": "close", "what": "above", "obj": {"src": "ema:20"}}]}],
              "sell": [{"when": {"src": "rsi:14", "what": "cross_down", "obj": {"num": 50}}}, dict(dn, **{"while": [{"fact": "delay", "op": "<=", "r": 3}, {"src": "trade:gain", "what": "above", "obj": {"num": 0}}]})]})
    chk("a rule in every word kind is accepted: a MACD cross with the close above an average and a negated level as conditions, a line of conditions alone (in an up-swing, the close above an EMA), a level's cross, a swing event with its delay and the last trade's gain",
        check(good) is good)
    bad = []
    for rr in (X({"buy": [up], "sell": []}),
               X({"buy": [{"when": {"src": SW, "what": "sideways"}}], "sell": [dn]}),
               X({"buy": [{"while": []}], "sell": [dn]}),
               X({"buy": [{"when": {"src": "rsi:14", "what": "cross_up"}}], "sell": [dn]}),
               X({"buy": [{"when": {"src": "sma:20", "what": "cross_up", "obj": {"src": "rsi:14"}}}], "sell": [dn]}),
               X({"buy": [{"when": {"src": "macd:12,26,9", "what": "cross_up_signal", "obj": {"num": 1}}}], "sell": [dn]}),
               X({"buy": [{"when": {"src": "boll:20,2", "what": "rising"}}], "sell": [dn]}),
               X({"buy": [{"when": {"src": SW, "what": "up_swing"}}], "sell": [dn]}),
               X({"buy": [{"when": {"src": "rsi:14", "what": "cross_up", "obj": {"num": 30}}, "while": [{"fact": "delay", "op": "<=", "r": 2}]}], "sell": [dn]}),
               {"buy": [{"on": {"src": SW, "ev": "upturn"}}], "sell": [{"on": {"src": SW, "ev": "downturn"}}]},
               {"buy": [up], "sell": [dn], "exec": "open"},
               X({"buy": [{"while": [{"src": "rsi:14", "what": "rising"}]}], "sell": [dn]}),
               X({"buy": [{"while": [{"src": "sma:200", "what": "price_above"}]}], "sell": [dn]}),
               {"buy": [{"when": {"src": SW, "what": "upturn"}}], "sell": [dn]},
               {"buy": [dict(up, exec="soon")], "sell": [dn]},
               {"buy": [dict(up, part=0.5)], "sell": [dn]},
               {"buy": [up], "sell": [dict(dn, part=0)]},
               {"buy": [up], "sell": [dn], "unclear": "maybe"},
               X({"buy": [{"while": [{"src": "volume", "what": "above_by", "obj": {"pct": 15, "src": "volume", "offset": -1}}]}], "sell": [dn]})):
        try:
            check(rr)
        except ValueError as e:
            bad.append(str(e))
    chk("loud: no way out (a buy line that buys, no sell line); a word the swings do not say; an empty line; a level's cross with no number; a price line crossing a line it is not comparable with; MACD's cross given an object; an indicator with no words; a while used as a when (in an up-swing); a delay on a line whose when is not a swing event; a rule written before the vocabulary; an execution beside the lines; rising (not a word); the price words (deleted 2026-10-16); a line without its execution, one not of the three; a buy line's part; a part of 0; an unclear minute neither hit nor missed; greater by (deleted 2026-10-17) - each an error",
        len(bad) == 19 and "before the rules' vocabulary" in bad[9] and "is not a while of" in bad[12] and "each line states its execution" in bad[13] and "needs a way out" in bad[0] and "a leaving line gives back a share" in bad[15] and "a leaving line gives back a share" in bad[16]
        and "is not a while of" in bad[18], bad)
    # A LINE'S ACT: a sell line that enters sells short, a buy line that leaves buys back - said only where it is not its side's first
    below20, above20 = {"src": "close", "what": "below", "obj": {"src": "sma:20"}}, {"src": "close", "what": "above", "obj": {"src": "sma:20"}}
    shorts = X({"sell": [{"while": [below20], "act": "enter"}], "buy": [{"while": [above20], "act": "leave"}]})
    both_ = X({"buy": [{"while": [above20]}, {"while": [above20], "act": "leave", "part": 0.5}], "sell": [{"while": [below20]}, {"while": [below20], "act": "enter"}]})
    stop_ = X({"sell": [{"while": [below20], "act": "enter"}],
               "buy": [{"exec": "resting", "act": "leave", "while": [{"src": "high", "what": "above", "obj": {"src": "position:entry", "add": {"k": 1.5, "src": "atr:14", "at": "entry"}}}]},
                       {"act": "leave", "while": [{"src": "close", "what": "below", "obj": {"src": "low", "take": "lowest", "since": "entry"}}, {"src": "position:held", "what": "above", "obj": {"num": 10}}]}]})
    act_ok = []
    for rr in (shorts, both_, stop_):
        try:
            act_ok.append(check(rr, A) is rr)
        except ValueError as e:
            act_ok.append(str(e))
    act_bad = []
    for rr in (X({"sell": [{"while": [below20], "act": "enter", "part": 0.5}], "buy": [{"while": [above20], "act": "leave"}]}),
               X({"buy": [{"while": [above20], "part": 0.5}], "sell": [{"while": [below20]}]}),
               X({"sell": [{"while": [below20], "act": "enter"}, {"while": [below20]}], "buy": [{"while": [above20]}]}),
               X({"buy": [{"while": [above20]}], "sell": [{"while": [below20], "act": "enter"}]}),
               X({"sell": [{"while": [below20], "act": "short"}], "buy": [{"while": [above20], "act": "leave"}]}),
               X({"buy": [{"while": [above20], "act": "enter"}], "sell": [{"while": [below20]}]}),
               X({"buy": [{"while": [above20], "act": "leave"}], "sell": [{"while": [below20]}]}),
               X({"sell": [{"while": [{"src": "close", "what": "below", "obj": {"src": "position:entry"}}], "act": "enter"}], "buy": [{"while": [above20], "act": "leave"}]}),
               X({"holding": {"set": "sp500", "grouping": {"g": "name"}, "legs": [{"share": 1.0, "who": "every"}]}, "slots": 1, "sell": [{"while": [below20], "act": "enter"}], "buy": [{"while": [above20], "act": "leave"}]})):
        try:
            check(rr, A)
            act_bad.append(None)
        except ValueError as e:
            act_bad.append(str(e))
    said_ = [act_words(s_, ln) for s_, ln in (("buy", {}), ("buy", {"act": "leave"}), ("buy", {"act": "leave", "part": None}), ("sell", {}), ("sell", {"part": None}), ("sell", {"act": "enter"}), ("sell", {"part": 0.5}), ("buy", {"act": "leave", "part": 0.25}))]
    chk("A LINE'S ACT: a short rule (sells short, buys back), a rule with both sides' lines (a share bought back), a resting buy-back stop at the entry + 1.5 x the ATR at entry and a buy-back reading since entry and the candles held - accepted; "
        "refused in words: a share on a line that enters (a sale short, a buy); a sale short with no buy back, a buy with no sale out (the way out); an act that is no word; the side's own first act said; no line that enters; the position on a line that enters; a short in a holding. "
        "The words, one table: buys / buys back all that is short / buys back a share of what is short / sells all that remains / sells a share of what is held / sells short, a share as its number",
        act_ok == [True, True, True] and None not in act_bad and len(act_bad) == 9 and "takes the name's whole slot" in act_bad[0] and "takes the name's whole slot" in act_bad[1]
        and "a line that sells short needs a way out: a buy line that buys back" in act_bad[2] and "a line that buys needs a way out: a sell line that sells" in act_bad[3]
        and "the act it can say is 'enter'" in act_bad[4] and "a buy line buys by saying nothing" in act_bad[5] and "needs a line that enters" in act_bad[6] and "a leaving line's" in act_bad[7] and "no holding's" in act_bad[8]
        and said_ == ["buys", "buys back all that is short", "buys back a share of what is short", "sells all that remains", "sells a share of what is held", "sells short", "sells 50% of what is held", "buys back 25% of what is short"]
        and entering(both_) == {("buy", 0), ("sell", 1)}, (act_ok, act_bad, said_))
    base_u ={"buy": [{"exec": "next_open", "while": [{"src": "close", "what": "above", "obj": {"src": "sma:20"}}]}], "sell": [{"exec": "next_open", "while": [{"src": "close", "what": "below", "obj": {"src": "sma:20"}}]}]}
    def u_ok(u, slots=1):
        try:
            check(dict(base_u, universe=u, slots=slots) if slots is not None else dict(base_u, universe=u))
            return True
        except ValueError:
            return False
    chk("THE UNIVERSE A STRATEGY TRADES (2026-10-20): one of the treemap's three, or a list of names - accepted with its slots; an unknown universe, an empty list, both at once, another shape - refused",
        u_ok({"kind": "sp500"}) and u_ok({"kind": "world"}) and u_ok({"list": ["AAPL@2018-01-02", "MSFT@2018-01-02"]}, 40)
        and not u_ok({"kind": "expanded"}) and not u_ok({"list": []}) and not u_ok({"kind": "sp500", "list": ["A"]}) and not u_ok("sp500") and not u_ok({"list": [1]}))
    def s_ok(rule):
        try:
            check(rule)
            return True
        except ValueError:
            return False
    chk("THE FIXED SLOT (2026-10-24): a universe without its slots, slots 0, a fraction, or slots on a strategy with no universe - refused, saying why",
        not u_ok({"kind": "sp500"}, None) and not u_ok({"kind": "sp500"}, 0) and not u_ok({"kind": "sp500"}, 2.5) and not s_ok(dict(base_u, slots=3)) and s_ok(base_u))
    chk("A DISTANCE MEASURES ITS OWN KIND (2026-10-21): close~%~sma:50 -> ('distance', price, price), a number compared; the ratio stays 'ratio'",
        measures("close~%~sma:50", "A")[0] == "distance" and measures("close~/~sma:50", "A")[0] == "ratio" and family("close~%~sma:50") == "line")
    # A UNIVERSE OF LIFELONG CLUSTERS (2026-11-02): a cluster grouping with a cadence and the averaging stated - refused by name otherwise
    _lg = {"g": "cluster", "set": "sp500", "window": "all", "res": "1D", "cadence": "1W"}
    _lb = [universe_bad({"lineages": _lg, "avg": "members"}), universe_bad({"lineages": _lg, "avg": "sometimes"}), universe_bad({"lineages": dict(_lg, cadence=None), "avg": "hold"}), universe_bad({"lineages": _lg})]
    chk("A UNIVERSE OF LIFELONG CLUSTERS: a cluster grouping with a cadence and its averaging is one; an averaging none of the three, a grouping with no cadence and an averaging left out are refused by name",
        _lb[0] is None and "rebalanced" in (_lb[1] or "") and "cadence" in (_lb[2] or "") and "lineages" in (_lb[3] or ""), _lb)
    # A GROUP'S BARE LINE IS ITS OWN BASE (2026-11-04)
    import groups as _grp
    GT_ = _grp.tag({"g": "sector", "set": "sp500"})
    bare_ = "group" + GT_ + "~s/1D"
    over_ = "gvalue" + GT_ + "(sma:50)~s/1D"

    def row_(src, obj):
        try:
            check({"buy": [{"exec": "next_open", "while": [{"src": src, "what": "above", "obj": obj}]}], "sell": [{"exec": "next_open", "while": [{"src": src, "what": "below", "obj": obj}]}]}, "T")
        except ValueError as e:
            return str(e)
        return None
    v_b, v_o = vocabulary(bare_), vocabulary(over_)
    chk("A GROUP'S BARE LINE IS ITS OWN BASE: its words take a line alone, a machine over it keeps a number and a line; only the bare line is the base",
        all(e[2] == "line" for e in v_b["when"] + v_b["while"]) and all(e[2] == "number|line" for e in v_o["when"] + v_o["while"]) and own_base(bare_) and not own_base(over_) and not own_base("close~s/1D") and not own_base("rank" + GT_ + "(ret:21)"), (v_b, v_o))
    n_, s_, b_, m_, t_ = row_(bare_, {"num": 100}), row_(bare_, {"src": bare_, "offset": -1}), row_(bare_, {"src": over_}), row_(over_, {"num": 95}), row_(over_, {"src": bare_})
    chk("...refused in words, a number and the line itself: it says why, naming no spec; the line against a machine over it, a machine against a number and against the line stand",
        "100 at every candle" in (n_ or "") and "~g" not in n_ and "100 at every candle" in (s_ or "") and b_ is None and m_ is None and t_ is None, (n_, s_, b_, m_, t_))
    # WHAT A RULE READS (2026-11-06): each row the comparison it makes, rows comparing the same two things one unit, by hand
    RA = "close~sSPDN@x/1D~/~close~sSPY@x/1D"
    RS = "sma:50(" + RA + ")"
    rd_ = {"buy": [{"while": [{"src": RA, "what": "below", "obj": {"src": RS}}, {"src": "sum:21(flow)", "what": "above", "obj": {"num": 0}}], "exec": "next_open"},
                   {"while": [{"src": "close", "what": "above", "obj": {"src": "sma:50"}}], "exec": "next_open"}],
           "sell": [{"while": [{"src": RS, "what": "below", "obj": {"src": RA}}], "exec": "next_open"},
                    {"while": [{"src": "sum:21(flow)", "what": "below", "obj": {"num": 0}}, {"src": "volume", "what": "above", "obj": {"num": 5, "per": "1D"}}], "exec": "next_open"},
                    {"while": [{"src": "position:held~s/1D", "what": "above", "obj": {"num": 5}}], "exec": "next_open"}]}
    U = reads(rd_)
    RK = "rank~l(close~s/1D~/~sma:50~s/1D)~s/1D"
    UK = reads({"buy": [{"while": [{"src": RK, "what": "top", "obj": {"num": 3}}], "exec": "next_open"}], "sell": [{"while": [{"src": RK, "what": "nottop", "obj": {"num": 3}}], "exec": "next_open"}]})
    chk("...a lifelong rank whose own line is a ratio is one line in its own words, its ratio inside its parentheses never cut (2026-11-07, the warm refused a leader top 3 alone)",
        len(UK) == 1 and UK[0]["lines"] == [RK] and UK[0]["short"] == [UK[0]["words"][0]] and UK[0]["refs"] == [3], UK)
    by = {tuple(u["lines"]): u for u in U}
    chk("WHAT A RULE READS (2026-11-06): the ratio below its SMA 50 to buy and the SMA above the ratio to sell are one unit of two lines and two rows; net flow against 0 one unit, 0 its level, "
        "both rows; each row said against the unit's first line (the SMA below the ratio: the ratio above it), its lines in the fewest words ('SPDN ÷ SPY', 'its SMA 50'); the close against its SMA 50 on its price; a number per a candle size said, never a level in the line's units; the position's line said, nothing drawn; in the order first read",
        [tuple(u["lines"]) for u in U] == [(RA, RS), ("sum:21(flow)",), ("close", "sma:50"), ("volume",), ()]
        and [r["side"] for r in by[(RA, RS)]["rows"]] == ["buy", "sell"] and [r["rel"] for r in by[(RA, RS)]["rows"]] == ["below", "above"] and by[(RA, RS)]["short"] == ["SPDN ÷ SPY", "its SMA 50"] and not by[(RA, RS)]["price"] and by[(RA, RS)]["refs"] == []
        and by[("sum:21(flow)",)]["refs"] == [0] and len(by[("sum:21(flow)",)]["rows"]) == 2 and by[("close", "sma:50")]["price"] is True
        and by[("volume",)]["refs"] == [] and "5 per 1 day candle" in by[("volume",)]["rows"][0]["said"] and U[-1]["lines"] == [] and U[-1]["refs"] == [5] and "SPDN" in by[(RA, RS)]["words"][0],
        [(u["lines"], u["refs"], u["price"], [r["said"] for r in u["rows"]]) for u in U])
    LR = "ln(close~sSPY@x/1D~/~close~sSPDN@x/1D)"
    chk("...A MACHINE OVER A LINE SAID SHORTER takes its own word and that line's short words: the log of SPY over SPDN is 'ln(SPY \u00f7 SPDN)', its average over it 'its SMA 50'; a machine over a line with no shorter words keeps its spoken words",
        _short(LR, LR) == "ln(SPY \u00f7 SPDN)" and _short("sma:50(" + LR + ")", LR) == "its SMA 50" and _short("sma:20(volume)", "close") == "SMA 20 of volume",
        (_short(LR, LR), _short("sma:20(volume)", "close")))
    import base64 as _b64
    import json as _json
    as_page = lambda r: "rule:" + _b64.urlsafe_b64encode(_json.dumps(r).encode("utf-8")).decode("ascii").rstrip("=")   # a rule as another writer spells it: its own key order, its own spaces
    r_a = {"buy": [{"exec": "next_open", "while": [{"src": "close~s/1D", "what": "above", "obj": {"num": 5.0}}]}], "sell": [{"exec": "next_open", "while": [{"src": "rsi:2.0", "what": "above", "obj": {"num": 70}}]}]}
    r_b = {"sell": [{"while": [{"obj": {"num": 70.0}, "what": "above", "src": "rsi:2"}], "exec": "next_open"}], "buy": [{"while": [{"obj": {"num": 5}, "what": "above", "src": "(close)~s/1D"}], "exec": "next_open"}]}
    w_a, w_b = written(as_page(r_a)), written(as_page(r_b))
    chk("THE WRITER WRITES EVERY FACT ONE WAY - a rule's: two spellings of one rule (its keys in another order, 5.0 for 5, a line's number and parentheses written another way) are one string; written again it is itself, a cost suffix in its writer's text, and it decodes to the rule",
        w_a == w_b and written(w_a) == w_a and written(as_page(r_a) + "~c0.0050/1.0/100/0") == w_a + "~c0.005/1/100/0" and decode(w_a)["buy"][0]["while"][0]["obj"]["num"] == 5
        and decode(w_a)["sell"][0]["while"][0]["src"] == "rsi:2" and resolved(as_page(r_b)) == w_a, (w_a[:60], w_b[:60]))
    # ONE DECLARATION: every machine of the registry says the unit of its output where it is defined; where it is drawn and what it is compared with both come from that alone
    import indicators as I_d
    usual = lambda k: k + (":" + ",".join(str(p[1]) for p in I_d.PARAMS.get(k, [])) if I_d.PARAMS.get(k) else "")
    word = lambda d: d not in (I_d.INPUT, I_d.TOTAL, I_d.SPREAD, I_d.PRICED, None) + I_d.PARTS_MEASURE
    bare_wrong = {k: drawn(usual(k)) for k in I_d.REGISTRY if I_d.REGISTRY[k][3] is not None and (drawn(usual(k)) == "candles") != (I_d.declared(k) in (I_d.INPUT, "price"))}
    ones = [k for k, v in I_d.REGISTRY.items() if v[1] == "c" and v[3] is not None and k != "close"]
    over_wrong = {}
    for x in ("rsi:14", "close~/~sma:5", "ret:5"):
        for k in ones:
            same = I_d.declared(k) == I_d.INPUT or (word(I_d.declared(k)) and (I_d.declared(k),) == unit_of(x))
            got = (drawn(usual(k) + "(" + x + ")") == "over", comparable(usual(k) + "(" + x + ")", x), unit_of(usual(k) + "(" + x + ")") == unit_of(x))
            if got != (same, same and family(usual(k) + "(" + x + ")") == "line", same):
                over_wrong[usual(k) + "(" + x + ")"] = got
    chk("ONE DECLARATION - AN INDICATOR IS DRAWN WHERE WHAT IT MEASURES IS DRAWN: every machine of the registry declares the unit of its output (a machine without one is refused); a machine of one line over an RSI, a ratio and a return is drawn on that line's pane, compared with it and of its unit exactly when its declaration gives its input's unit; "
        "of the candles, on them exactly when its unit is their price. The world: an average, a lag, a fit of a line on its pane and comparable with it, an RSI of an RSI too; a total over n candles its own pane and no comparison with what it totals (an average of the same n is); an RSI of a price, a return, a ratio, a change, a rank their own",
        not bare_wrong and not over_wrong and I_d.declarations_refused(I_d.REGISTRY) == [] and I_d.declarations_refused({"new": (None, "c", ("line",), "line")}) == ["new"]
        and drawn("each(ema:4(close~/~othersgeo))") == "over" and drawn("each(sma:12(close~/~othersgeo))") == "over" and drawn("each(rsi:14(close~/~othersgeo))") == "own"
        and drawn("sma:5(rsi:14(close~/~othersgeo))") == "over" and drawn("rsi:14(rsi:14)") == "over" and comparable("rsi:14(rsi:14)", "rsi:14")
        and drawn("sum:21(flow)") == "own" and not comparable("sum:21(flow)", "flow") and comparable("sum:21(flow)", "sum:21(flow)~s/1D") is not None and comparable("sma:21(flow)", "flow") and drawn("sma:21(flow)") == "over"
        and comparable("lag:21", "close") and comparable("kalman:20", "close") and drawn("kalman:20") == "candles" and drawn("rvwap") == "candles" and drawn("atr:14") == "own"
        and drawn("sma:20") == "candles" and drawn("rsi:14") == "own" and drawn("ret:21") == "own" and drawn("close~/~sma:5") == "own" and drawn("sma:3(close~/~sma:5)") == "over"
        and drawn("sma:3(close~/~sma:5)~d") == "own" and drawn("rank~usp500(sma:5)") == "own", (bare_wrong, over_wrong))
    # A RANK READS WHAT HAS NO SCALE: A PRICE OVER ANOTHER LINE IS STILL A PRICE LEVEL - by construction, each line's sides read
    refused_ = ["$others", "sma:12($others)", "close~/~othersgeo", "sma:12(close~/~othersgeo)", "close~/~close~sAAPL", "close~/~2", "sma:50", "atr:14", "close~d"]
    ranked_ = ["close~/~sma:20", "ret:21($others)", "ret:21(sma:12($others))", "$others~%~sma:12($others)", "rsi:14", "close~%~sma:20", "close~/~atr:14", "ret:21", "dollars", "sum:21(flow)", "close~/~close~s/1W"]
    rank_said = lambda: ([s_ for s_ in refused_ if rank_refusal(s_) is None], [s_ for s_ in ranked_ if rank_refusal(s_) is not None])
    miss_, extra_ = rank_said()
    chk("A RANK READS WHAT HAS NO SCALE: A PRICE OVER ANOTHER LINE IS STILL A PRICE LEVEL - each member ÷ the others, an SMA 12 of it, a close over the others' line, over another security's close, over a number refused; a close over its own SMA 20 or its ATR, a return over 21 candles of each member ÷ the others and of its SMA 12, its distance to its own SMA 12, an RSI given a rank",
        not miss_ and not extra_, (miss_, extra_))
    chk("...THE WORDS NAME THE SHARE PRICE AND WHAT TO READ INSTEAD: each member ÷ the others still holds each name's own share price (a price over a line that starts at 100); a close over AAPL's, over a number, each its own reason",
        rank_refusal("$others") == "each member ÷ the others still holds each name's own share price (a price over a line that starts at 100): a rank among its peers orders them by dollars a share. " + RANK_READS
        and "another security's price" in rank_refusal("close~/~close~sAAPL") and "a price over a number" in rank_refusal("close~/~2") and "is a price level" in rank_refusal("sma:50"), rank_refusal("$others"))
    owner_ = globals()["_scale"]
    try:
        globals()["_scale"] = lambda s_: (None, None) if I_d.split_ratio(I_d.resolve(s_)) is not None or I_d.is_each(I_d.resolve(s_)) else owner_(s_)   # BROKEN ON PURPOSE: the old word, every ratio has no scale
        red_ratio = rank_said()[0]
        globals()["_scale"] = lambda s_: ((("price", None), "group") if I_d.split_ratio(I_d.resolve(s_)) is not None and owner_(I_d._OPERAND.match(I_d.split_ratio(I_d.resolve(s_))[1]).group(1))[0] else owner_(s_))   # BROKEN ON PURPOSE: a ratio never cancels, its outer machines ignored
        red_cancel = rank_said()[1]
    finally:
        globals()["_scale"] = owner_
    chk("...RED under each break: every ratio said to have no scale (the old word) lets each member ÷ the others and its SMA be ranked; a ratio that never cancels refuses a close over its own SMA 20 and the return of each member ÷ the others",
        "$others" in red_ratio and "sma:12($others)" in red_ratio and "close~/~close~sAAPL" in red_ratio and "close~/~sma:20" in red_cancel and "ret:21($others)" in red_cancel, (red_ratio, red_cancel))
    # THE POSITION'S VALUE: read like a line by any line, at an offset or the highest / lowest of its last n or since the position's entry,
    # + k x the same; never at entry (100 by its definition) nor at a size; the group's in a rule of the member alone, its one-leg parts refused
    mem = {"src": "each(close~/~othersgeo)", "what": "above", "obj": {"num": 1}}
    giveback = lambda s_: {"src": s_, "what": "below", "obj": {"src": s_, "take": "highest", "since": "entry", "add": {"k": -0.1, "src": s_, "take": "highest", "since": "entry"}}}

    def said_v(rows, buy_rows=None):
        try:
            check({"buy": [{"while": buy_rows or [mem], "exec": "next_open"}], "sell": [{"while": rows, "exec": "next_open"}]})
            return None
        except ValueError as e:
            return str(e)
    ok_v = [said_v([giveback("group:value")]), said_v([giveback("position:value")]), said_v([{"src": "group:value", "offset": -1, "what": "below", "obj": {"num": 95}}]),
            said_v([{"src": "position:value", "take": "lowest", "n": 3, "what": "below", "obj": {"num": 95}}]), said_v([mem], [mem, {"src": "group:value", "what": "above", "obj": {"num": 100}}]),
            said_v([{"src": "group:held~s/1D", "what": "above", "obj": {"num": 5}}])]
    no_v = [said_v([{"src": "group:value", "at": "entry", "what": "below", "obj": {"num": 1}}]), said_v([{"src": "group:entry", "what": "below", "obj": {"num": 1}}]), said_v([{"src": "group:sold", "what": "above", "obj": {"num": 0}}]),
            said_v([giveback("group:value")], [{"src": "close", "what": "above", "obj": {"num": 1}}]), said_v([{"src": "position:value~s/1D", "what": "below", "obj": {"num": 1}}]),
            said_v([{"src": "group:value", "what": "below", "obj": {"src": "close"}}])]
    chk("THE POSITION'S VALUE IS READ LIKE A LINE: the give-back of the group's and of the leg's (below its highest since entry + -0.1 x the same), an offset, the lowest of the last 3, an entering line reading the group's, the group's candles held - all taken",
        ok_v == [None] * 6, ok_v)
    chk("...REFUSED IN WORDS: at entry (100 by its definition), the group's entry price and share sold (one leg's facts: read the member's), the group's in a rule of no member, a size on the value, the value against a price",
        no_v[0] == VALUE_AT_ENTRY and no_v[1] == GROUP_LEG["group:entry"] and no_v[2] == GROUP_LEG["group:sold"] and no_v[3] == GROUP_NOT_MEMBER and no_v[4] is not None and "candle size" in no_v[4] and no_v[5] is not None and "measure" in no_v[5], no_v)
    names_ok = [said_v([{"src": "group:names", "what": "above", "obj": {"num": 1}}]), said_v([{"src": "position:names", "what": "below", "obj": {"num": 1}}]),
                said_v([{"src": "group:names", "offset": -1, "what": "above", "obj": {"num": 0}}]), said_v([mem], [mem, {"src": "group:names", "what": "below", "obj": {"num": 1}}])]
    names_no = [said_v([{"src": "group:names", "at": "entry", "what": "above", "obj": {"num": 1}}]), said_v([{"src": "group:names", "take": "highest", "n": 3, "what": "above", "obj": {"num": 1}}]),
                said_v([{"src": "position:names", "take": "lowest", "since": "entry", "what": "below", "obj": {"num": 1}}]), said_v([{"src": "group:names", "what": "above", "obj": {"num": 1}}], [{"src": "close", "what": "above", "obj": {"num": 1}}]),
                said_v([{"src": "position:names~s/1D", "what": "above", "obj": {"num": 1}}]), said_v([{"src": "group:names", "what": "above", "obj": {"src": "close"}}])]
    chk("THE NAMES HELD ARE A COUNT READ AS IT STANDS OR AT AN OFFSET: the group's and the leg's against a number, the group's at the close before, an entering line reading the group's - all taken",
        names_ok == [None] * 4, names_ok)
    chk("...REFUSED IN WORDS: at entry, the highest / lowest of a stretch (a count is read at one close), the group's in a rule of no member, a size on it, the count against a price",
        names_no[0] == NAMES_STANDS and names_no[1] == NAMES_STANDS and names_no[2] == NAMES_STANDS and names_no[3] == GROUP_NOT_MEMBER and names_no[4] is not None and "candle size" in names_no[4] and names_no[5] is not None and "measure" in names_no[5], names_no)
    import basket_strategy as _bsk
    key_row = {"src": "close~s" + _bsk.LINE, "what": "above", "obj": {"num": 1}}
    k_ok, k_no = said_v([key_row]), said_v([key_row], [{"src": "close", "what": "above", "obj": {"num": 1}}])
    chk("THE CLUSTER'S CANDLE SPELLED WITH THE LINE'S KEY is taken in a rule of the member, refused in words (one text) in a rule that holds no member",
        k_ok is None and k_no == LINE_NOT_MEMBER, (k_ok, k_no))
    over = []
    for u_ in ({"kind": "sp500"}, {"list": ["AAPL"]}):
        try:
            check({"buy": [{"while": [mem], "exec": "next_open"}], "sell": [{"while": [dict(mem, what="below")], "exec": "next_open"}], "universe": u_, "slots": 10})
            over.append(None)
        except ValueError as e:
            over.append(str(e))
    chk("A RULE OF THE MEMBER OVER A COLLECTION is refused in words at the rule's check (the S&P 500, a list), the same rule with no collection taken",
        over == [MEMBER_OVER_COLLECTION] * 2 and said_v([mem]) is None, (over, said_v([mem])))
    import dataset_query as dq_
    recs_ = [{"t": "OLD@2018-01-02", "label": "NEW", "holder": True, "labels": [["OLD", "2018-01-02", "2020-06-30"], ["NEW", "2020-07-01", "2026-10-07"]]}]
    was_ = dq_._load
    dq_._load = lambda: {"mtime": ("rig", 7.0), "recs": recs_, "by_t": {m["t"]: m for m in recs_}}
    try:
        kept_ = {"buy": [{"when": {"src": "close~sOLD@2019-09-03/1D", "what": "above", "obj": {"num": 1}}, "exec": "next_open"}], "universe": {"list": ["OLD@2019-09-03", "OLD@2018-01-02"]}, "name": "OLD@2019-09-03", "note": "close~sOLD@2019-09-03/1D dip"}
        read_ = _loaded(encode(kept_))
        units_ = (measures("high~sOLD@2019-09-03/1D", "OLD@2018-01-02"), measures("high", "OLD@2019-09-03"), same_units("close~sOLD@2019-09-03/1D", "atr:14~sOLD@2018-01-02/1D"),
                  add_refused("close", "atr:14~sOLD@2019-09-03/1D", "OLD@2018-01-02"), add_refused("close~sOLD@2018-01-02/1D", "atr:14", "OLD@2019-09-03"),
                  same_units("close~sOLD@2018-01-02/1D", "atr:14~sZZZ@2020-01-01/1D"))
    finally:
        dq_._load = was_
    chk("A UNIT NAMES A SECURITY, NOT A SPELLING (rules._security): a line on an id its security no longer stands under and the chart under the record's id - or the reverse - are one security's price, and its ATR is added to it (the vocabulary's add, the rule's check); the ATR of an id nobody carried is another security's",
        units_[:2] == (("price", "OLD@2018-01-02"),) * 2 and units_[2] is True and units_[3] is None and units_[4] is None and units_[5] is False, units_)
    chk("A RULE IS KEPT TEXT, READ THROUGH THE LANGUAGE'S DOOR BY ITS OWN PLACES: an id its security no longer stands under, a line's subject (~s) and a list's member, is read under its record's id; a value at no security's place - a name of an id's form, a note holding a line - as written",
        read_["buy"][0]["when"]["src"] == "close~sOLD@2018-01-02/1D" and read_["universe"]["list"] == ["OLD@2018-01-02"] * 2
        and read_["name"] == "OLD@2019-09-03" and read_["note"] == "close~sOLD@2019-09-03/1D dip", read_)
    print("RESULT: " +("ALL PASS" if not fails else "%d FAILURES: %s" % (len(fails), fails)))
    return not fails


if __name__ == "__main__":
    if "--selftest" in sys.argv:
        sys.exit(0 if _selftest() else 1)
