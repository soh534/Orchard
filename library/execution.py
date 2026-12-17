"""HOW A STRATEGY'S WANTS BECOME ORDERS: entries, exits and stops are concepts apart from any strategy; a strategy
CHOOSES them, and the choices are part of what the strategy is - the chart draws it, the engine validates it and the paper book trades it
with the same choices. Their decision times dictate what the strategy may read, and only consistent choices can be made. A strategy
states ONLY THE CHOICES THAT APPLY TO IT: a choice its other choices settle is not part of its definition.

  ENTRY     resting     the buy rests at its level from the decision before; it fills the moment the price reaches it (at the open
                        when the candle opens through it)
            next_open   judged at the candle's close on the whole candle; bought at the next candle's open
            at_close    judged a minute before the candle's close on the candle so far; bought at the candle's close
  EXIT      the same three, for every exit the strategy takes - its own exits and its stop
  STOP      the form of a TRAILING stop, stated only when the strategy's stop trails (any other stop is an ordinary stop order at its level):
            trailing    IBKR's trailing stop: its line moves with every new high by itself (it rests at the broker, so the exits rest)
            replaced    an ordinary stop order whose level the strategy replaces at each decision
  UNCLEAR   stated only when a minute CAN be unclear - two events inside one minute whose order changes the result. That needs exits
            resting at levels AND either a resting buy (filled inside a minute, its stop live from the fill: the rest of that minute
            may or may not have touched it) or IBKR's trailing stop (its line moves inside a minute). One run is one side, so buys never
            rest on both sides of the price. Anything else fills at a candle's open or close, before a resting exit is live, against exits
            that do not move between decisions: no minute can be unclear, the strategy states nothing, and if one ever were the run
            stops naming it (the matcher's 'halt').
            hit         a minute that cannot say whether a resting exit was touched after the buy counts it as touched
            missed      ... as not touched
  END INPUT swings on a price known only when the candle ends - the closes, or each candle's VWAP - act only at the next open, entry
            and exits: the input is their signal, known only after the candle.
  DECISION  derived, never chosen: a minute before the candle's close when the entry or the exits act at the close (the prices through
            the minute before that - the 15:49 decision reads through the 15:48 minute), else the candle's close. A strategy decides at one
            moment, so at_close and next_open never mix.

Where the candle ends a session, next_open is the next session's opening auction (a market-on-open) and at_close the closing auction (a
market-on-close, sent before the exchange's cutoff); inside a session - an intraday candle - next_open is a market order at the candle's end
(the next print) and at_close a market order a minute before it.

EACH LINE ITS OWN: a strategy's buy lines and sell lines each state their
kind - a stop sold at the next open beside a target resting at its level. The law is the same over lines (check_lines): every kind from
its list, ONE decision moment for the whole strategy (no line at the next open beside one at the close; resting fits either), resting only
for a line with a level known before the candle trades, an end input only at the next open, the unclear minute stated exactly when an exit
rests and a buy rests (or the stop trails). A strategy of one buy line and one exit line is an Execution; a rule's execution is its
lines' (Lines).

The rule lives here once: `check_lines` refuses what cannot be; `panel` / `panel_lines` say the same rule to the add row and the rule
editor (which options a select offers, which a select is fixed to, whether the stop's form and the unclear minute exist) - the browser keeps
no copy.

Run: python execution.py"""
import sys
from dataclasses import dataclass

import env                                               # before any native library: OpenBLAS reads its thread count as it loads (env.py)
import numpy as np

import exchange_time as XT
import matcher as M

ENTRIES = ("resting", "next_open", "at_close")
EXITS = ENTRIES
LINE_WORDS = {"resting": "rests at its level", "next_open": "at the next open", "at_close": "at the close"}   # a line's execution, as its header says it
NO_LEVEL = "this line has no level to rest at"
ONE_MOMENT = "the next open and the close never stand together in one rule"
END_INPUT = "this line reads a candle's end: it acts at the next open only"
STOPS = ("trailing", "replaced")
UNCLEARS = ("hit", "missed")
ENGINE_UNCLEAR = {"hit": "stopped", "missed": "held"}             # the matcher's setting for an unclear candle of the finest prices
MARGIN = XT.size_of("1m")[1].length                              # at_close decides a minute before the order must go (15:49 before a 15:50 cutoff: the prices through the minute before)

WORDS = {
    ("entry", "resting"): "resting buy at the level",
    ("entry", "next_open"): "buy at the next open",
    ("entry", "at_close"): "buy at the close, decided a minute before",
    ("exit", "resting"): "exits resting at their levels",
    ("exit", "next_open"): "exits at the next open",
    ("exit", "at_close"): "exits at the close, decided a minute before",
    ("stop", "trailing"): "IBKR trailing stop",
    ("stop", "replaced"): "stop replaced at each decision",
    ("unclear", "hit"): "unclear minute: stop assumed hit",
    ("unclear", "missed"): "unclear minute: stop assumed missed",
}


def check_lines(buys, sells, enters, unclear=None, end_input=frozenset(), levels=frozenset(), trailing=False):
    """THE EXECUTION LAW OVER A STRATEGY'S LINES (see the module head): `buys` / `sells` - each buy / sell line's kind; `enters` - the
    lines ({("buy" | "sell", i)}) that ENTER (from nothing held), every other one leaving what is held; `end_input` - the lines whose swings
    read a price known only when the candle ends; `levels` - the lines with a level known before the candle trades (only they can rest);
    `trailing` - the exit is IBKR's trailing stop. Raises naming what cannot be."""
    for side, kinds in (("buy", buys), ("sell", sells)):
        for i, k in enumerate(kinds):
            if k not in ENTRIES:
                raise ValueError("the %s is one of %s, got %r" % ("entry" if (side, i) in enters else "exit", ", ".join(ENTRIES), k))
            if (side, i) in end_input and k != "next_open":
                raise ValueError("swings on the closes or the VWAP act only at the next open - their input is known only when the candle ends")
            if k == "resting" and (side, i) not in levels:
                raise ValueError(("an entry" if (side, i) in enters else "an exit") + " with no level cannot rest - a line of conditions alone is judged at a "
                                 "close: it acts at the next open or at the close")
    if {"next_open", "at_close"} <= set(buys) | set(sells):
        raise ValueError("a strategy decides at one moment: an entry or exit at the close is decided a minute before it, one at the next "
                         "open after it - they cannot be mixed")
    rest = [(side, i) for side, kinds in (("buy", buys), ("sell", sells)) for i, k in enumerate(kinds) if k == "resting"]
    possible = unclear_lines(rest, enters, trailing)
    if possible and unclear not in UNCLEARS:
        raise ValueError("these choices can meet an unclear minute: the strategy states it, one of %s, got %r" % (", ".join(UNCLEARS), unclear))
    if not possible and unclear is not None:
        raise ValueError("no minute can be unclear with these choices (%s): the strategy states nothing for it, got %r" % (why_lines_clear(rest, enters), unclear))


def unclear_lines(rest, enters, trailing=False):
    """CAN A MINUTE BE UNCLEAR OVER LINES: where two resting orders on the two sides of the price can be live at once - an entry and an exit of
    the other side (a buy and the sale that leaves it; a sale short and the buy back), or two entries of the two sides while flat; never two
    exits (a long and a short are never held at once) - or a resting exit beside IBKR's trail. `rest`: the resting lines, {(side, i)}."""
    return any(x[0] != y[0] and (x in enters or y in enters) for x in rest for y in rest) or (trailing and any(x not in enters for x in rest))


def why_lines_clear(rest, enters):
    """Why no minute can be unclear over lines, in words (asked when none can)."""
    return "no exit rests at a level" if all(x in enters for x in rest) else "the entry fills at an open or a close, never inside a minute"


def unclear_possible(entry, exit, stop):
    """Can a minute be unclear under these choices? Only when the exits rest at levels and either the buy rests or the stop is IBKR's
    trail (see the module head)."""
    return exit == "resting" and (entry == "resting" or stop == "trailing")


def why_clear(entry, exit):
    """Why no minute can be unclear, in words (only asked when unclear_possible is False)."""
    return "no exit rests at a level" if exit != "resting" else "the buy fills at an open or a close, never inside a minute, and no stop trails"


@dataclass(frozen=True)
class Execution:
    entry: str
    exit: str
    stop: str = None                                              # a trailing stop's form; None for any other stop, or none
    unclear: str = None                                           # None where no minute can be unclear

    def check(self, trail, end_input=False, rest_entry=True, rest_exit=True):
        """Refuses a set of choices no strategy can be, given the strategy's own facts: `trail` - its stop trails; `end_input` - its swings
        read a price known only when the candle ends (the closes or the VWAP); `rest_entry` / `rest_exit` - its buys / its exits have a
        level to rest at (the strategy chip: a line of conditions alone has none, 2026-10-03). Every value from its list, one decision
        moment, IBKR's trail only resting, an end input only at the next open, resting only where there is a level, the stop's form
        exactly when the stop trails, the unclear minute exactly when one can happen."""
        if trail and self.stop not in STOPS:
            raise ValueError("a trailing stop states its form, one of %s, got %r" % (", ".join(STOPS), self.stop))
        if not trail and self.stop is not None:
            raise ValueError("the stop's form is a trailing stop's choice - this strategy's stop does not trail, got %r" % self.stop)
        if self.stop == "trailing" and self.exit != "resting":
            raise ValueError("IBKR's trailing stop rests at the broker and fires the minute it is touched: its exits rest")
        check_lines((self.entry,), (self.exit,), {("buy", 0)}, self.unclear, {("buy", 0), ("sell", 0)} if end_input else frozenset(),
                    {x for x, ok in ((("buy", 0), rest_entry), (("sell", 0), rest_exit)) if ok}, self.stop == "trailing")   # one buy line, one exit line: the one law
        return self

    @property
    def unclear_possible(self):
        return unclear_possible(self.entry, self.exit, self.stop)

    def kinds(self):
        """The kinds its lines act by: its entry's and its exit's."""
        return {self.entry, self.exit}

    @property
    def before_close(self):
        """True when the strategy decides a minute before the candle's close (on the candle so far), False when at its close."""
        return self.entry == "at_close" or self.exit == "at_close"

    @property
    def matcher_unclear(self):
        """The matcher's setting: the strategy's choice, or 'halt' where none can happen - if one ever did, the run stops naming it."""
        return ENGINE_UNCLEAR[self.unclear] if self.unclear is not None else "halt"

    def words(self):
        """The choices in words, as the chart's legend and the books pane say them - only those the strategy states."""
        return ([WORDS[("entry", self.entry)], WORDS[("exit", self.exit)]] + ([WORDS[("stop", self.stop)]] if self.stop else [])
                + ([WORDS[("unclear", self.unclear)]] if self.unclear else []))

    def text(self):
        """As the spec writes it: entry/exit, then the stop's form and the unclear minute where stated ('next_open/resting/replaced')."""
        return "/".join([self.entry, self.exit] + [x for x in (self.stop, self.unclear) if x])

    def reads(self):
        """What the strategy reads at its decision, in words (the panel shows it; derived from the choices)."""
        return ("decides a minute before each candle's close, on the candle so far" if self.before_close
                else "decides at each candle's close, on the whole candle")


@dataclass(frozen=True)
class Lines:
    """A RULE'S EXECUTION, LINE BY LINE (2026-10-17): each buy line's and each sell line's kind, the lines that enter (rules.entering), and
    the unclear minute where one can happen - checked against the rule's own facts (check: the lines whose swings end their candle, the lines
    with a level). What the run loop and the chart ask of an execution: before_close, matcher_unclear, moment (the kind a decision's market
    orders take), words, reads, text."""
    buys: tuple
    sells: tuple
    enters: frozenset
    unclear: str = None

    def check(self, end_input=frozenset(), levels=frozenset()):
        check_lines(self.buys, self.sells, self.enters, self.unclear, end_input, levels)
        return self

    def kinds(self):
        """The kinds its lines act by."""
        return set(self.buys) | set(self.sells)

    @property
    def before_close(self):
        return "at_close" in self.buys + self.sells

    @property
    def moment(self):
        return "at_close" if self.before_close else "next_open"

    @property
    def matcher_unclear(self):
        return ENGINE_UNCLEAR[self.unclear] if self.unclear is not None else "halt"

    def words(self):
        say = {"resting": "resting at its level", "next_open": "at the next open", "at_close": "at the close, decided a minute before"}
        return (["buy line %d %s" % (i + 1, say[k]) for i, k in enumerate(self.buys)] + ["sell line %d %s" % (i + 1, say[k]) for i, k in enumerate(self.sells)]
                + ([WORDS[("unclear", self.unclear)]] if self.unclear else []))

    def reads(self):
        return ("decides a minute before each candle's close, on the candle so far" if self.before_close
                else "decides at each candle's close, on the whole candle")

    def text(self):
        return "/".join(self.buys) + "|" + "/".join(self.sells) + ("|" + self.unclear if self.unclear else "")


def panel_lines(buys, sells, enters, unclear, end_input=frozenset(), levels=frozenset()):
    """THE RULE EDITOR'S CHOICES, LINE BY LINE (2026-10-17) - the same law check_lines enforces, said for the editor: {"buy" / "sell": [{"value":
    the line's kind after the law ("" where the others rule it out), "offered": {kind: True | False}, "why": {kind not offered: the words}}], "unclear": {"state": "choose" |
    "none" | "later", "text"}, "decides": words}. A kind is offered where the line can take it beside the others: next open and the close
    never together, resting only with a level, an end input at the next open only. `enters`: the lines that enter (rules.entering)."""
    moment = next((k for k in buys + sells if k in ("next_open", "at_close")), None)

    def why_not(side, i, k):
        if (side, i) in end_input and k != "next_open":
            return END_INPUT
        if k == "resting" and (side, i) not in levels:
            return NO_LEVEL
        if k in ("next_open", "at_close") and moment is not None and k != moment:
            return ONE_MOMENT
        return None

    def offers(side, i):
        return {k: why_not(side, i, k) is None for k in ENTRIES}

    out = {}
    for side, kinds in (("buy", buys), ("sell", sells)):
        out[side] = [{"value": k if k and offers(side, i).get(k) else "", "offered": offers(side, i), "why": {k: why_not(side, i, k) for k in ENTRIES if why_not(side, i, k)}} for i, k in enumerate(kinds)]
    vals = [x["value"] for x in out["buy"] + out["sell"]]
    rest = [(side, i) for side in ("buy", "sell") for i, x in enumerate(out[side]) if x["value"] == "resting"]
    if not all(vals):
        unc = {"state": "later", "text": "unclear minute: depends on the choices before it"}
    elif unclear_lines(rest, enters):
        unc = {"state": "choose", "text": None}
    else:
        unc = {"state": "none", "text": "unclear minute: cannot happen - " + why_lines_clear(rest, enters)}
    out["unclear"] = unc
    out["decides"] = Lines(tuple(x["value"] for x in out["buy"]), tuple(x["value"] for x in out["sell"]), frozenset(enters)).reads() if all(vals) else ""
    return out


def parse(tail):
    """'next_open/resting/replaced' -> Execution: the entry, the exit, then the stop's form and the unclear minute where stated, in that
    order (their words are their own, so each is known by its word). Not checked - the strategy's facts are not known here."""
    parts = tail.split("/")
    if len(parts) < 2 or len(parts) > 4:
        raise ValueError("a strategy's execution is entry/exit[/stop form][/unclear minute], got %r" % tail)
    stop = unclear = None
    for w in parts[2:]:
        if w in STOPS and stop is None and unclear is None:
            stop = w
        elif w in UNCLEARS and unclear is None:
            unclear = w
        else:
            raise ValueError("after the entry and the exit come the trailing stop's form (%s) and the unclear minute (%s), each once and in "
                             "that order: %r" % (", ".join(STOPS), ", ".join(UNCLEARS), tail))
    return Execution(parts[0], parts[1], stop, unclear)


def panel(end_input, entry, exit, trail, form, rest_entry=True, rest_exit=True):
    """The choices of one buy line and one exit line, given what is chosen so far ("" = not yet): the SAME rule check() enforces, said for the
    panel. Returns {"values": what each select holds after the rule (a value the others rule out is cleared, a fixed one set), "entry" /
    "exit": {"fixed": the only value or None, "offered": {value: True | False (greyed)}}, "form": None (no trailing stop: no select) or
    {"offered": ...}, "unclear": {"state": "choose" | "none" | "later", "text": the greyed select's words}, "decides": words or ""}.
    `end_input`: the swings read the closes or the VWAP; `rest_entry` / `rest_exit`: the buys / the exits have a level to rest at."""
    fixed = "next_open" if end_input else None

    def offered(other, can_rest):
        return {v: (fixed is None or v == fixed) and not ({v, other} >= {"next_open", "at_close"}) and (can_rest or v != "resting") for v in ENTRIES}

    if fixed:
        entry = exit = fixed
    if entry and not offered(exit, rest_entry)[entry]:
        entry = ""
    if exit and not offered(entry, rest_exit)[exit]:
        exit = ""
    forms = {"trailing": exit in ("", "resting"), "replaced": True} if trail else None
    stop = (form if form and forms[form] else "") if trail else None
    if not (entry and exit and (stop or not trail)):
        unc = {"state": "later", "text": "unclear minute: depends on the choices before it"}
    elif unclear_possible(entry, exit, stop):
        unc = {"state": "choose", "text": None}
    else:
        unc = {"state": "none", "text": "unclear minute: cannot happen - " + why_clear(entry, exit)}
    return {"values": {"entry": entry, "exit": exit, "form": stop or ""},
            "entry": {"fixed": fixed, "offered": offered(exit, rest_entry)}, "exit": {"fixed": fixed, "offered": offered(entry, rest_exit)},
            "form": None if not trail else {"offered": forms}, "unclear": unc,
            "decides": Execution(entry, exit).reads() if entry and exit else ""}


def decision_times(cal, ends, before_close):
    """THE DECISION MOMENTS for candles ending at `ends` (numpy, nanoseconds; 2026-11-06, a series' every candle at once): at each end, or -
    before_close - a minute before its close is set: before the exchange's market-on-close cutoff when its prices end at its last trading
    day's close (the closing auction), else a minute before its prices end (exchange_time.price_ends) - one rule at every size."""
    ends = np.asarray(ends, dtype=np.int64)
    if not before_close:
        return ends.copy()
    pe = XT.price_ends(cal, ends)
    return np.where(pe == XT.last_closes(cal, ends), pe - XT.MOC_CUTOFF - MARGIN, pe - MARGIN)


def decision_time(cal, end, before_close):
    """decision_times for one candle, on the calendar's one-moment forms (exchange_time.price_end, last_close)."""
    end = int(end)
    if not before_close:
        return end
    pe = XT.price_end(cal, end)
    return pe - XT.MOC_CUTOFF - MARGIN if pe == XT.last_close(cal, end) else pe - MARGIN


def act(kind, side, qty, why, *, level=None, reached=False, ends_session=True, children=(), oca=None):
    """ONE order for one want under its execution kind, or None: resting -> a stop order at the level (it rests until touched); next_open
    -> when the candle reached the level, a market-on-open (a market order inside a session); at_close -> when the candle so far reached
    it, a market-on-close (a market order inside a session). `reached` is the strategy's own judgement on what it may read."""
    if kind == "resting":
        if level is None:
            return None
        return M.Order(side, "STP", level, qty, why, children=tuple(children), oca=oca)
    if not reached:
        return None
    if kind == "next_open":
        return M.Order(side, "MOO" if ends_session else "MKT", None, qty, why, children=tuple(children), oca=oca)
    if kind == "at_close":
        return M.Order(side, "MOC" if ends_session else "MKT", None, qty, why, children=tuple(children), oca=oca)
    raise ValueError("an execution kind is one of %s: %r" % (ENTRIES, kind))


def _raises(f):
    try:
        f()
        return False
    except ValueError:
        return True


def _selftest():
    fails = []

    def chk(name, cond, note=""):
        if not cond:
            fails.append(name)
        print(("PASS " if cond else "FAIL "), name, note)

    def refused(ex, trail, end_input=False):
        try:
            ex.check(trail, end_input)
            return None
        except ValueError as e:
            return str(e)

    X = Execution
    ok = X("next_open", "resting", "replaced").check(trail=True)
    chk("the books' flagship is a valid set with no unclear minute: buy at the next open, exits resting, the trailing stop replaced at each decision - no minute can be unclear, so the matcher halts if one ever were",
        ok.before_close is False and ok.unclear_possible is False and ok.matcher_unclear == "halt" and ok.text() == "next_open/resting/replaced")
    chk("a resting buy with IBKR's trail, unclear minutes assumed missed: valid, decided at the close", X("resting", "resting", "trailing", "missed").check(trail=True).matcher_unclear == "held")
    chk("a buy at the next open with IBKR's trail: the line moves inside a minute - the unclear minute is stated", X("next_open", "resting", "trailing", "hit").check(trail=True).matcher_unclear == "stopped")
    chk("a resting buy and resting exits with a fixed stop: the buy fills inside a minute - the unclear minute is stated, no form", X("resting", "resting", None, "hit").check(trail=False).text() == "resting/resting/hit")
    chk("a buy at the close with exits at the close: decided a minute before the close; nothing rests, nothing to state", X("at_close", "at_close", "replaced").check(trail=True).before_close is True)
    chk("a resting buy with exits at the close: decided a minute before the close (the exits dictate the moment)", X("resting", "at_close").check(trail=False).before_close is True)
    chk("swings on the closes at the next open: valid", X("next_open", "next_open").check(trail=False, end_input=True).text() == "next_open/next_open")
    for why, ex, trail, end_input, word in (
            ("a buy at the next open with exits at the close - two decision moments", X("next_open", "at_close"), False, False, "one moment"),
            ("IBKR's trailing stop with exits at the next open - the trail rests at the broker", X("resting", "next_open", "trailing"), True, False, "rests"),
            ("an unknown value, named", X("open", "resting", None, "hit"), False, False, "entry is one of"),
            ("a form on a stop that does not trail", X("next_open", "resting", "replaced"), False, False, "does not trail"),
            ("a trailing stop without its form", X("next_open", "resting"), True, False, "states its form"),
            ("an unclear minute where none can happen (the books' flagship with 'hit')", X("next_open", "resting", "replaced", "hit"), True, False, "no minute can be unclear"),
            ("an unclear minute where none can happen (no exit rests)", X("resting", "next_open", None, "missed"), False, False, "no exit rests"),
            ("no unclear minute where one can happen", X("resting", "resting"), False, False, "can meet an unclear minute"),
            ("the closes with a resting buy", X("resting", "next_open"), False, True, "only at the next open"),
            ("the closes with exits resting", X("next_open", "resting"), False, True, "only at the next open")):
        r = refused(ex, trail, end_input)
        chk("REFUSED: %s" % why, word in (r or ""), str(r))
    chk("THE SPEC ROUND TRIP: each word known by its own list, written back the same; the order is the form then the unclear minute",
        all(parse(t).text() == t for t in ("next_open/resting/replaced", "resting/resting/hit", "resting/resting/trailing/missed", "at_close/at_close"))
        and all(_raises(lambda t=t: parse(t)) for t in ("resting", "resting/resting/hit/replaced", "resting/resting/hit/hit", "a/b/c/d/e", "resting/resting/later")))

    # THE PANEL SAYS THE RULE: every full set of choices it offers (the unclear minute as it says) is valid, and every one it greys is refused
    agree = total = 0
    bad = []
    for end_input in (False, True):
        for trail in (False, True):
            for re_ in (True, False):
                for rx_ in (True, False):
                    for e in ENTRIES:
                        for x in EXITS:
                            for f in (STOPS if trail else ("",)):
                                p = panel(end_input, e, x, trail, f, rest_entry=re_, rest_exit=rx_)
                                shown = p["values"] == {"entry": e, "exit": x, "form": f}
                                for u in (None,) + UNCLEARS:
                                    total += 1
                                    says = shown and (p["unclear"]["state"] == "choose") == (u is not None)
                                    try:
                                        X(e, x, f or None, u).check(trail, end_input, rest_entry=re_, rest_exit=rx_); valid = True
                                    except ValueError:
                                        valid = False
                                    agree += says == valid
                                    if says != valid:
                                        bad.append((end_input, trail, re_, rx_, e, x, f, u, says, valid))
    chk("THE PANEL AND THE CHECK ARE ONE RULE: over every set of choices (%d), the panel offers exactly the valid ones (%d agree) - a side with no level to rest at (the strategy chip's lines of conditions alone) included" % (total, agree),
        agree == total and total == 4 * 2 * (3 * 3 * 1 + 3 * 3 * 2) * 3, str(bad[:4]))
    p1 = panel(True, "", "", True, "")
    p2 = panel(False, "next_open", "", False, "")
    p3 = panel(False, "next_open", "next_open", True, "trailing")
    p4 = panel(False, "next_open", "resting", True, "replaced")
    p5 = panel(False, "resting", "resting", False, "")
    p6 = panel(False, "resting", "", False, "")
    chk("THE PANEL BY CASE: the closes fix both at the next open; a next-open buy greys exits at the close; IBKR's trail is cleared and greyed when the exits do not rest; the flagship's unclear minute cannot happen and says why; a resting buy with resting exits asks for it; before the exits it waits",
        p1["values"]["entry"] == p1["values"]["exit"] == "next_open" and p1["entry"]["fixed"] == "next_open" and p1["entry"]["offered"] == {"resting": False, "next_open": True, "at_close": False}
        and p2["exit"]["offered"]["at_close"] is False and p2["exit"]["offered"]["resting"] is True and p2["form"] is None
        and p3["values"]["form"] == "" and p3["form"]["offered"]["trailing"] is False and p3["unclear"]["state"] == "later"
        and p4["unclear"] == {"state": "none", "text": "unclear minute: cannot happen - the buy fills at an open or a close, never inside a minute, and no stop trails"}
        and p5["unclear"]["state"] == "choose" and p6["unclear"]["state"] == "later" and p4["decides"] == "decides at each candle's close, on the whole candle",
        str((p1["values"], p3["values"], p4["unclear"])))
    o1 = act("resting", "BUY", 1.0, "turn", level=104.5)
    o2 = act("next_open", "BUY", 1.0, "turn", reached=True)
    o3 = act("at_close", "SELL", 5.0, "stop", reached=True)
    o4 = act("next_open", "BUY", 1.0, "turn", reached=False)
    o5 = act("at_close", "SELL", 5.0, "stop", reached=True, ends_session=False)
    chk("the orders: resting = a stop order at the level; next_open reached = a market-on-open; at_close reached = a market-on-close; not reached = nothing; inside a session = a market order",
        (o1.kind, o1.level) == ("STP", 104.5) and o2.kind == "MOO" and o3.kind == "MOC" and o3.qty == 5.0 and o4 is None and o5.kind == "MKT")
    cal = XT.Calendar.xnys()
    end = XT.stretch(cal, "2024-03-04", "2024-03-04")[1]                   # the trading day's candle ends at the next midnight
    end_e = XT.stretch(cal, "2025-11-28", "2025-11-28")[1]
    end_w = XT.stretch(cal, "2024-03-04", "2024-03-08")[1]
    hour = XT.span(cal, XT.et("2024-03-04", "14:00"), "1h")[1]             # 13:30 - 14:30
    chk("the decision time, one rule at every size: at the candle's end (the trading day's at midnight); acting at the close, a minute before the market-on-close cutoff (15:49) when its prices end at the session's close - a trading day, a week, the session's last hour - 12:49 on an early close; a minute before its end inside the session (14:29)",
        decision_time(cal, end, False) == end and XT.wall(decision_time(cal, end, True))[-5:] == "15:49" and XT.wall(decision_time(cal, end_w, True)) == "2024-03-08 15:49"
        and XT.wall(decision_time(cal, end_e, True))[-5:] == "12:49" and XT.wall(decision_time(cal, hour, True))[-5:] == "14:29"
        and XT.wall(decision_time(cal, XT.span(cal, XT.et("2024-03-04", "15:45"), "1h")[1], True))[-5:] == "15:49")
    every = np.arange(XT.et("2025-11-24", "00:00"), XT.et("2025-12-02", "00:00"), MARGIN, dtype=np.int64)   # a week with an early close and a weekend, at every step of the decision's margin
    one = all(decision_time(cal, t_, bc) == w_ for bc in (False, True) for t_, w_ in zip(every.tolist(), decision_times(cal, every, bc).tolist()))
    chk("THE ONE-CANDLE DECISION TIME IS THE MANY-CANDLE ONE (decision_time = decision_times): at every step of a week holding an early close and a weekend, at each end and before the close", one)
    chk("the words the chart says: only the choices stated", X("next_open", "resting", "replaced").words() == ["buy at the next open", "exits resting at their levels", "stop replaced at each decision"]
        and X("resting", "resting", None, "hit").words() == ["resting buy at the level", "exits resting at their levels", "unclear minute: stop assumed hit"])
    # EACH LINE ITS OWN (2026-10-17): the article's exits - the stop and the rest at the next open, the target resting - beside a buy at the next open
    B0 = frozenset({("buy", 0)})                                       # a buy line that enters, the sell lines leaving
    L = Lines(("next_open",), ("next_open", "resting", "next_open"), B0)
    ok_lines = not _raises(lambda: L.check(levels={("sell", 1)}))
    bad = [_raises(lambda: Lines(("next_open",), ("at_close", "resting"), B0).check(levels={("sell", 1)})),
           _raises(lambda: Lines(("next_open",), ("next_open", "resting"), B0).check(levels=set())),
           _raises(lambda: Lines(("resting",), ("resting",), B0).check(levels={("buy", 0), ("sell", 0)})),
           _raises(lambda: Lines(("resting",), ("next_open",), B0, "hit").check(levels={("buy", 0)})),
           _raises(lambda: Lines(("at_close",), ("at_close",), B0).check(end_input={("sell", 0)}))]
    pl = panel_lines(("next_open",), ("next_open", "resting"), B0, None, levels={("sell", 1)})
    # THE UNCLEAR MINUTE OVER BOTH SIDES: two resting orders on the two sides of the price live at once - a sale short resting with its buy back
    # resting (the mirror of a buy and its sale), or a resting buy beside a resting sale short from flat - needs it stated; a buy back resting
    # beside a sale resting, each an exit of its own side (a long and a short are never held at once), does not
    S1 = frozenset({("sell", 0)})                                      # a sale short entering, the buy line buying back
    BS = frozenset({("buy", 0), ("sell", 1)})                          # a buy and a sale short entering; sell 0 and buy 1 leaving
    lv = {("buy", 0), ("sell", 0), ("buy", 1), ("sell", 1)}
    two_sides = [_raises(lambda: Lines(("resting",), ("resting",), S1).check(levels=lv)), not _raises(lambda: Lines(("resting",), ("resting",), S1, "hit").check(levels=lv)),
                 _raises(lambda: Lines(("resting", "next_open"), ("next_open", "resting"), BS).check(levels=lv)),
                 not _raises(lambda: Lines(("next_open", "resting"), ("resting", "next_open"), BS).check(levels=lv)),
                 _raises(lambda: Lines(("next_open", "resting"), ("resting", "next_open"), BS, "hit").check(levels=lv))]
    pl2 = panel_lines(("next_open", "resting"), ("resting", "next_open"), BS, None, levels=lv)
    chk("THE UNCLEAR MINUTE OVER BOTH SIDES: a resting sale short with its resting buy back must state it, and may; a resting buy beside a resting sale short must; a resting buy back beside a resting sale (two exits) cannot - stated is refused, and the panel says none can happen",
        all(two_sides) and pl2["unclear"]["state"] == "none" and "no minute" not in pl2["unclear"]["text"] and "never inside a minute" in pl2["unclear"]["text"], (two_sides, pl2["unclear"]))
    chk("EACH LINE ITS OWN: a buy at the next open, a stop and the rest at the next open, a target resting at its level - accepted, deciding at each close; refused: "
        "a line at the close beside one at the next open, resting with no level, a resting buy and exit without the unclear minute stated, an unclear minute "
        "where none can happen, an end input at the close; the editor's panel offers each line what the others leave it (the close greyed beside the next "
        "open, resting only where there is a level)", ok_lines and L.before_close is False and L.moment == "next_open" and all(bad)
        and pl["sell"][1]["value"] == "resting" and pl["sell"][0]["offered"] == {"resting": False, "next_open": True, "at_close": False} and pl["unclear"]["state"] == "none", (ok_lines, bad, pl))
    print("RESULT:", "ALL PASS" if not fails else "%d FAIL" % len(fails))
    return not fails


if __name__ == "__main__":
    sys.exit(0 if _selftest() else 1)
