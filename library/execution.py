"""HOW A STRATEGY'S WANTS BECOME ORDERS (2026-10-01): entries, exits and stops are concepts apart from any strategy; a strategy
CHOOSES them, and the choices are part of what the strategy is - the chart draws it, the engine validates it and the paper book trades it
with the same choices. Their decision times dictate what the strategy may read, and only consistent choices can be made.

  ENTRY     resting     the buy rests at its level from the decision before; it fills the moment the price reaches it (at the open
                        when the candle opens through it)
            next_open   judged at the candle's close on the whole candle; bought at the next candle's open
            at_close    judged a minute before the candle's close on the candle so far; bought at the candle's close
  EXIT      the same three, for every exit the strategy takes - its own exits and its stop
  STOP      trailing    IBKR's trailing stop: its line moves with every new high by itself (it rests at the broker, so the exits rest)
            replaced    an ordinary stop order whose level the strategy replaces at each decision
  UNCLEAR   hit         a minute that cannot say whether a resting exit was touched after the buy counts it as touched
            missed      ... as not touched
  DECISION  derived, never chosen: a minute before the candle's close when the entry or the exits act at the close (the prices through
            the minute before that - the 15:49 decision reads through the 15:48 minute), else the candle's close. A strategy decides at one
            moment, so at_close and next_open never mix.

Where the candle ends a session, next_open is the next session's opening auction (a market-on-open) and at_close the closing auction (a
market-on-close, sent before the exchange's cutoff); inside a session - an intraday candle - next_open is a market order at the candle's end
(the next print) and at_close a market order a minute before it.

Run: python execution.py"""
import sys
from dataclasses import dataclass

import matcher as M

ENTRIES = ("resting", "next_open", "at_close")
EXITS = ENTRIES
STOPS = ("trailing", "replaced")
UNCLEARS = ("hit", "missed")
ENGINE_UNCLEAR = {"hit": "stopped", "missed": "held"}             # the matcher's setting for an unclear minute
MARGIN_MIN = 1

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


@dataclass(frozen=True)
class Execution:
    entry: str
    exit: str
    stop: str
    unclear: str

    def check(self):
        """Refuses a set of choices no strategy can be: every value from its list, one decision moment, IBKR's trail only resting."""
        for what, v, allowed in (("entry", self.entry, ENTRIES), ("exit", self.exit, EXITS), ("stop", self.stop, STOPS), ("unclear", self.unclear, UNCLEARS)):
            if v not in allowed:
                raise ValueError("the %s is one of %s, got %r" % (what, ", ".join(allowed), v))
        if {self.entry, self.exit} >= {"next_open", "at_close"}:
            raise ValueError("a strategy decides at one moment: an entry or exit at the close is decided a minute before it, one at the next "
                             "open after it - they cannot be mixed")
        if self.stop == "trailing" and self.exit != "resting":
            raise ValueError("IBKR's trailing stop rests at the broker and fires the minute it is touched: its exits rest")
        return self

    @property
    def before_close(self):
        """True when the strategy decides a minute before the candle's close (on the candle so far), False when at its close."""
        return self.entry == "at_close" or self.exit == "at_close"

    @property
    def matcher_unclear(self):
        return ENGINE_UNCLEAR[self.unclear]

    def words(self):
        """The choices in words, as the chart's legend and the books pane say them."""
        return [WORDS[("entry", self.entry)], WORDS[("exit", self.exit)], WORDS[("stop", self.stop)], WORDS[("unclear", self.unclear)]]

    def reads(self):
        """What the strategy reads at its decision, in words (the panel shows it; derived from the choices)."""
        return ("decides a minute before each candle's close, on the candle so far" if self.before_close
                else "decides at each candle's close, on the whole candle")


def decision_time(cal, date, t_close, before_close):
    """The decision instant for a candle ending at `t_close` (minutes): at its end, or - before_close - a minute before the order must go:
    before the exchange's market-on-close cutoff when the candle ends its session, else a minute before the candle's end."""
    if not before_close:
        return t_close
    if t_close == cal.close(date):
        return cal.moc_cutoff(date) - MARGIN_MIN
    return t_close - MARGIN_MIN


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


def _selftest():
    fails = []

    def chk(name, cond, note=""):
        if not cond:
            fails.append(name)
        print(("PASS " if cond else "FAIL "), name, note)

    def refused(**k):
        try:
            Execution(**k).check()
            return None
        except ValueError as ex:
            return str(ex)

    ok = Execution("next_open", "resting", "replaced", "hit").check()
    chk("today's flagship reading is a valid set: buy at the next open, exits resting, the stop replaced at each decision", ok.before_close is False and ok.matcher_unclear == "stopped")
    chk("resting buy with IBKR's trail, unclear minutes assumed missed: valid, decided at the close", Execution("resting", "resting", "trailing", "missed").check().matcher_unclear == "held")
    chk("a buy at the close with exits at the close: decided a minute before the close", Execution("at_close", "at_close", "replaced", "hit").check().before_close is True)
    chk("a resting buy with exits at the close: decided a minute before the close (the exits dictate the moment)", Execution("resting", "at_close", "replaced", "hit").check().before_close is True)
    chk("REFUSED: a buy at the next open with exits at the close - two decision moments", "one moment" in (refused(entry="next_open", exit="at_close", stop="replaced", unclear="hit") or ""))
    chk("REFUSED: IBKR's trailing stop with exits at the next open - the trail rests at the broker", "rests" in (refused(entry="resting", exit="next_open", stop="trailing", unclear="hit") or ""))
    chk("REFUSED: an unknown value, named", "entry is one of" in (refused(entry="open", exit="resting", stop="replaced", unclear="hit") or ""))
    o1 = act("resting", "BUY", 1.0, "turn", level=104.5)
    o2 = act("next_open", "BUY", 1.0, "turn", reached=True)
    o3 = act("at_close", "SELL", 5.0, "stop", reached=True)
    o4 = act("next_open", "BUY", 1.0, "turn", reached=False)
    o5 = act("at_close", "SELL", 5.0, "stop", reached=True, ends_session=False)
    chk("the orders: resting = a stop order at the level; next_open reached = a market-on-open; at_close reached = a market-on-close; not reached = nothing; inside a session = a market order",
        (o1.kind, o1.level) == ("STP", 104.5) and o2.kind == "MOO" and o3.kind == "MOC" and o3.qty == 5.0 and o4 is None and o5.kind == "MKT")
    import timeline as TL
    cal = TL.Calendar.xnys()
    cl = cal.close("2024-03-04")
    early = cal.close("2025-11-28")
    chk("the decision time: at the close; a minute before the market-on-close cutoff (15:49) when it acts at the close; 12:49 on an early close; a minute before an intraday candle's end",
        decision_time(cal, "2024-03-04", cl, False) == cl and TL.wall(decision_time(cal, "2024-03-04", cl, True))[-5:] == "15:49"
        and TL.wall(decision_time(cal, "2025-11-28", early, True))[-5:] == "12:49" and decision_time(cal, "2024-03-04", cl - 60, True) == cl - 61)
    chk("the words the chart says", Execution("next_open", "resting", "replaced", "hit").words() == ["buy at the next open", "exits resting at their levels", "stop replaced at each decision", "unclear minute: stop assumed hit"])
    print("RESULT:", "ALL PASS" if not fails else "%d FAIL" % len(fails))
    return not fails


if __name__ == "__main__":
    sys.exit(0 if _selftest() else 1)
