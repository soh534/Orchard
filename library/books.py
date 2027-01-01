# -*- coding: utf-8 -*-
"""THE BOOKS FOUNDATION: a BOOK is a rule on a list with a capital and a mode - the field's five stages as five
small functions, each pure, each rigged on its own:

  universe   (the book, a date, a names-provider)     -> the names the rule runs on today (a constant list, or a rule as of the date)
  alpha      (the book, one name's data, a day)        -> its resting orders for the next session and whether it holds   (the
                                                          engine: the book's strategy run over the data at its candle size)
  allocation (the book, its state, a buy at a level)   -> whole shares for the slot
  risk       (the book, its state, the orders)         -> the orders, or a halt
  execution                                            -> library/brokers: sim | ibkr-paper | ibkr-live (the mode)

The DEFINITIONS live in git (books/<name>.json, validated here, unknown keys refused); the mutable STATE lives under
.local/state/books/<name>/ as an append-only ledger and its snapshot (library/ledger.py). Nothing here does I/O beyond reading a
definition; the trader (app/trader.py) is the only caller with a clock and a broker. The records below are the vocabulary every
layer speaks; they serialise as plain dicts (the ledger is JSON lines)."""
import contextlib
import json
import os
from dataclasses import dataclass, field, asdict
import env  # noqa: E402,F401                        # where this process stands: where its starter named it, else a session's own (env.stand_as)
import fileio

MODES = ("sim", "ibkr-paper", "ibkr-live")
REPICK = ("never", "monthly", "quarterly", "yearly")
BOOK_KEYS = {"name", "rule", "res", "list", "slots", "capital", "mode", "repick", "costs"}
MIX_RULE = "mix:"                                             # A BOOK WHOSE RULE IS A SAVED MIX: rule "mix:<name>" - the pane's own key for it; the sleeves, their allocations, the reset and the borrowing are the mix's (library/mix.py), the book names it
MIX_KEYS = {"name", "rule", "capital", "mode", "costs"}       # a mix book's file: no list, slots or res of its own (each sleeve's rows name their candles; each sleeve its slots)
SAVED_RULE = "saved:"                                         # A BOOK OF ONE STRATEGY NAMES A SAVED STRATEGY (rule "saved:<name>", the pane's own key for it): the rule is the saved strategy's buy / sell lines, the names, slots and candles the book's
RES = ("1D", "1W", "1M")                                      # a book's candle size: the trader decides at a session's close (a day, a week's last session, a month's)
COST_KEYS = {"per_share", "min", "slip"}                      # THE COSTS a sim book pays (2026-09-26): the commission per share, the least per order, slippage in dollars per share per side
LIST_KEYS_NAMES = {"names"}
LIST_KEYS_RULE = {"rule", "universe", "top", "window"}


@dataclass
class Book:
    """A book's definition - the git side. `rule`: the saved strategy it trades ("saved:<name>") or the saved mix ("mix:<name>"); `res`:
    the candle size it decides at (1D | 1W | 1M); `list`: {"names": [...]} or
    {"rule": "beta", "universe": "sp500macro", "top": 20, "window": 252}; `slots`: the most positions held at once, each a slice;
    `capital`: the paper (or live) capital the slices are cut from; `mode`: sim | ibkr-paper | ibkr-live; `repick`: when a rule
    list is re-picked."""
    name: str
    rule: str
    res: str
    list: dict
    slots: int
    capital: float
    mode: str = "sim"
    repick: str = "never"
    costs: dict | None = None                                 # the cost model a sim book's broker pays (None = the pure model); a paper or live book pays the broker's real fee

    @property
    def mix(self):
        """The saved mix this book trades (rule "mix:<name>"), or None for a book of one strategy."""
        return self.rule[len(MIX_RULE):] if self.rule.startswith(MIX_RULE) else None

    @property
    def saved(self):
        """The saved strategy this book trades (rule "saved:<name>"), or None for a mix book."""
        return self.rule[len(SAVED_RULE):] if self.rule.startswith(SAVED_RULE) else None


@dataclass
class Order:
    """One resting order as the trader places it: the alpha's order (side / type / level / pct / floor / why / children) with the
    book's ticker and quantity on it, and a client id the broker echoes back."""
    ticker: str
    side: str
    type: str
    level: float | None
    qty: int
    why: str
    pct: float | None = None
    floor: float | None = None
    children: list = field(default_factory=list)
    coid: str = ""
    mark: float | None = None                                 # the close a next-open order was decided at (2026-10-03): its trail child sits under it at IBKR until the fill is known
    sleeve: str = ""                                          # the sleeve whose rule asked for it (a mix book, 2026-10-25); "" for a book of one strategy


@dataclass
class Fill:
    """What the broker reports happened: the exchange date, the name, the side, the price and quantity, the order's why."""
    t: str
    ticker: str
    side: str
    price: float
    qty: int
    why: str
    coid: str = ""
    fee: float = 0.0                                          # the broker's commission on this execution, as reported (2026-09-26); the sim's fills carry 0
    sleeve: str = ""                                          # the sleeve the filled order belonged to (a mix book, 2026-10-25), read from the order's client id
    at: str = ""                                              # WHEN the execution happened, as the broker stamps it (IBKR: "YYYYMMDD-HH:MM:SS", 2026-09-28): the order the ledger takes fills in; the sim's carry none


@dataclass
class Position:
    ticker: str
    qty: int
    entry: float
    t: str                                                    # the exchange date of the fill that opened it
    why: str = "turn"
    coid: str = ""                                            # the client id of the order that opened it: its later pieces add to this position
    sleeve: str = ""                                          # the sleeve holding this lot (a mix book, 2026-10-25): two sleeves may hold one ticker, each its own lot


@dataclass
class BookState:
    """The mutable side, rebuilt from the ledger (ledger.replay) and checked against its snapshot on every start."""
    name: str
    cash: float
    positions: dict = field(default_factory=dict)             # ticker -> Position
    names: list = field(default_factory=list)                 # the list in force
    picked_on: str | None = None
    status: str = "running"                                   # running | paused | halted | removed
    reason: str = ""
    last_t: str | None = None                                 # the last exchange date the book completed
    decided: str | None = None                                # the newest close the book's orders were decided from (an orders record's "from", 2026-10-03)
    closed: str | None = None                                 # THE LAST CLOSED DAY: the newest day an orders record was decided from or an undecided record closes - the book stands at the trading day after it (ledger.stands)
    capital: float = 0.0                                      # THE ALLOCATION IN FORCE (2026-09-28): the file's capital until a capital record moves it
    sleeves: dict = field(default_factory=dict)               # A MIX BOOK'S SLEEVES (2026-10-25): sleeve -> {"cash": its own cash (negative = borrowed), "base": the money handed at the last reset}

    def by_ticker(self):
        """The book's position per ticker: every sleeve's lot of it summed (the broker's own view)."""
        out = {}
        for p in self.positions.values():
            out[p.ticker] = out.get(p.ticker, 0) + p.qty
        return {tk: q for tk, q in out.items() if q}


def validate(d, mixes=None, saved=None):
    """A definition dict -> Book, loudly: unknown keys, a bad mode, a rule that names no saved strategy or one the model refuses (`saved`:
    the saved strategies, read from the store when not given), a list of neither shape. A MIX BOOK
    (rule "mix:<name>", 2026-10-25): its file carries the name, the rule, a capital and a mode alone; the saved mix must exist
    (`mixes`: the saved mixes, read from the store when not given) - its sleeves are the pane's business, checked when it runs."""
    if not isinstance(d, dict):
        raise ValueError("a book is an object")
    if str(d.get("rule", "")).startswith(MIX_RULE):
        extra = set(d) - MIX_KEYS
        if extra:
            raise ValueError("book %r: a mix book carries %s alone - unknown keys %s" % (d.get("name"), sorted(MIX_KEYS), sorted(extra)))
        missing = {"name", "rule", "capital"} - set(d)
        if missing:
            raise ValueError("book %r: missing %s" % (d.get("name"), sorted(missing)))
        if mixes is None:
            import mix as _mix
            mixes = _mix.every()
        if str(d["rule"])[len(MIX_RULE):] not in mixes:
            raise ValueError("book %r: no saved mix named %r" % (d.get("name"), str(d["rule"])[len(MIX_RULE):]))
        d = dict(d, res="", list={}, slots=0)
    else:
        extra = set(d) - BOOK_KEYS
        if extra:
            raise ValueError("book %r: unknown keys %s" % (d.get("name"), sorted(extra)))
        missing = {"name", "rule", "res", "list", "slots", "capital"} - set(d)
        if missing:
            raise ValueError("book %r: missing %s" % (d.get("name"), sorted(missing)))
    b = Book(name=str(d["name"]), rule=str(d["rule"]), res=str(d["res"]), list=dict(d["list"]), slots=int(d["slots"]), capital=float(d["capital"]), mode=str(d.get("mode", "sim")), repick=str(d.get("repick", "never")),
             costs=(dict(d["costs"]) if d.get("costs") is not None else None))
    if b.costs is not None:
        bad = set(b.costs) - COST_KEYS
        if bad or not all(isinstance(b.costs.get(k, 0), (int, float)) and b.costs.get(k, 0) >= 0 for k in COST_KEYS):
            raise ValueError("book %s: costs is {per_share, min, slip}, numbers >= 0, got %s" % (b.name, b.costs))
    if not b.name or "/" in b.name or "\\" in b.name or b.name.startswith("."):
        raise ValueError("book name %r: a plain word (it names a folder)" % b.name)
    if b.mix is not None:
        if b.mode not in MODES:
            raise ValueError("book %s: mode %r (one of %s)" % (b.name, b.mode, MODES))
        if b.capital <= 0:
            raise ValueError("book %s: capital > 0" % b.name)
        return b                                              # the mix's sleeves run on the rule engine; the trader places their next-open orders (library/mixbook.py)
    if b.res not in RES:
        raise ValueError("book %s: res %r (one of %s: the trader decides at a session's close)" % (b.name, b.res, RES))
    if b.mode not in MODES:
        raise ValueError("book %s: mode %r (one of %s)" % (b.name, b.mode, MODES))
    if b.repick not in REPICK:
        raise ValueError("book %s: repick %r (one of %s)" % (b.name, b.repick, REPICK))
    if b.slots < 1 or b.capital <= 0:
        raise ValueError("book %s: slots >= 1 and capital > 0" % b.name)
    keys = set(b.list)
    if keys == LIST_KEYS_NAMES:
        if not b.list["names"] or not all(isinstance(x, str) and x for x in b.list["names"]):
            raise ValueError("book %s: list.names is a non-empty list of tickers" % b.name)
        if b.repick != "never":
            raise ValueError("book %s: a constant list is never re-picked" % b.name)
    elif keys == LIST_KEYS_RULE:
        if b.list["rule"] != "beta":
            raise ValueError("book %s: list rule %r (v1 knows: beta)" % (b.name, b.list["rule"]))
        if int(b.list["top"]) < 1 or int(b.list["window"]) < 30:
            raise ValueError("book %s: list.top >= 1, list.window >= 30" % b.name)
        if b.repick == "never":
            raise ValueError("book %s: a rule list needs a repick cadence" % b.name)
    else:
        raise ValueError("book %s: list is {names: [...]} or {rule, universe, top, window}, got %s" % (b.name, sorted(keys)))
    model(b, saved=saved)                                     # the engine must run it and the trader place its orders
    return b


PLACED = ("next_open", "next_open")                           # (entry, exit) the trader places on the engine so far: market-on-open orders only - a resting order, a market-on-close and IBKR's trailing order wait until their rows at IBKR are proven against the engine's


def slug_of(name):
    """A BOOK'S NAME FROM A MIX'S (2026-10-25): lower case, every run of anything but a letter or a digit one underscore, at most 40 -
    a plain word (it names a folder and leads every client id)."""
    import re
    s = re.sub(r"[^a-z0-9]+", "_", str(name).lower()).strip("_")[:40].strip("_")
    if not s:
        raise ValueError("a book's name needs a letter or a digit: %r" % (name,))
    return s


def recipe(book, saved=None):
    """THE RULE A BOOK OF ONE STRATEGY TRADES: the saved strategy its rule names (`saved`: the saved strategies, read from the store when
    not given), decoded from its spec - refused in words when the book names none, when it is not long only, when a row reads the
    chart's candles (a paper book has no chart), when it carries what the book itself says (a universe: the book's list names what it
    trades) or what a book does not place (a holding, a board), or when a line acts other than at the next open (PLACED)."""
    import indicators as I
    import rule_strategy as RS
    import rules as RL
    import saved_strategies as _ss
    import exchange_time as XT
    if book.saved is None:
        raise ValueError("book %s: rule %r - a book names a saved strategy (%s<name>) or a saved mix (%s<name>)" % (book.name, book.rule, SAVED_RULE, MIX_RULE))
    saved = _ss.every() if saved is None else saved
    R = saved.get(book.saved)
    if R is None:
        raise ValueError("book %s: no saved strategy named %r" % (book.name, book.saved))
    spec = R.get("spec")
    if not isinstance(spec, str) or not spec.startswith("rule:"):
        raise ValueError("book %s: the saved strategy %r is not a buy / sell rule" % (book.name, book.saved))
    rule = RL.decode(I.split_costs(spec)[0])
    whose = "the saved strategy %r" % book.saved
    long_only_rule(book.name, whose, rule)
    if RS.read_sizes(rule, XT.size_named(1, "day")) != RS.read_sizes(rule, XT.size_named(1, "week")):
        raise ValueError("book %s: %s has a row that reads the chart's candles - a paper book has no chart: name the candles in every row and save it again" % (book.name, whose))
    for key, words in (("universe", "a universe - the book's list names what it trades"), ("holding", "a holding - a paper book's orders are not a holding's yet"),
                       ("board", "a board - a paper book holds a fixed slot per name, and a board's shares are not its orders yet")):
        if rule.get(key):
            raise ValueError("book %s: %s carries %s" % (book.name, whose, words))
    if RS.lines_of(rule, book.res).kinds() != {PLACED[0]}:
        raise ValueError("book %s: %s - the trader places entries and exits at the next open only, so far" % (book.name, whose))
    return rule


def model(book, ticker="-", saved=None):
    """THE BOOK'S STRATEGY ON THE ENGINE (2026-10-02): the saved strategy's rule (library/rule_strategy.py) over one name, deciding at the
    ends of the candles its rows read - refused loudly where recipe refuses it."""
    import rule_strategy as RS
    stg = RS.Rule(ticker, recipe(book, saved), book.res)
    stg.drawn = False                                         # a book's piece: no chart reads its candles
    return stg


def long_only_rule(name, whose, rule):
    """A PAPER BOOK IS LONG ONLY, for a rule too (rules.py: a line's act): a rule with a sell line that enters (sells short) or a buy line
    that leaves (buys back) is refused for the book, in words naming `whose` rule it is - the trader places buys from nothing held and
    sales of what is held."""
    import rules as RL
    for side in ("buy", "sell"):
        for i, ln in enumerate(rule[side]):
            if RL.act_of(side, ln) != RL.ACTS[side][0]:
                raise ValueError("book %s: %s - its %s line %d %s, and a book is long only: it buys from nothing held and sells what is held"
                                 % (name, whose, side, i + 1, RL.ACT_WORDS[(side, RL.act_of(side, ln), False)]))
    if any((RL.book_line(s_) or "").startswith("group:") for s_ in RL.rule_srcs(rule)):
        raise ValueError("book %s: %s reads the position of a group - all it holds of the group together - and a book holds each name on its own: no group's position is a book's yet" % (name, whose))


_CAL = []


def _calendar():
    if not _CAL:
        import exchange_time as XT
        import timeline as TL
        _CAL.append(XT.Calendar.xnys())
    return _CAL[0]


def alpha(book, ticker, source, end, cal=None):
    """THE MODEL OF ONE NAME AT THE END OF TRADING DAY t (2026-10-02, the book on the engine; one rule at every size 2026-10-11): the book's
    strategy run by the engine (simulate.run) over the name's data as it stood at that moment (`source`, a timeline.Source, cut there), at
    the book's candle size, its book carried to that moment by the matcher (a weekly strategy's Wednesday: its Monday open filled, nothing
    decided since). Returns (rows, held): the orders resting then - what rests at the broker during the next session - in the trader's
    shape (side, type, level, pct, floor, why, children), quantities left to the book; and whether the model holds then. A run that stops
    (no data for what it must read) is an error, never a guess; a run not known through `end` (a candle it decides on not yet seen through
    its end - simulate.Run.known) raises timeline.NotKnownYet, never the state of an earlier moment."""
    import simulate as S
    import timeline as TL
    import exchange_time as XT
    cal = cal or _calendar()
    stg = model(book, ticker)
    res = S.run(stg, ticker, TL.Truncated(source, cal, end), cal, unclear=stg.ex.matcher_unclear, until=end)
    if res.halted is not None:
        raise RuntimeError("book %s: %s: the model stopped at %s: %s" % (book.name, ticker, XT.wall(res.halted["at"]), res.halted["why"]))
    if res.known < end:                                       # THE MODEL AT A MOMENT IS KNOWN OR IS NOT: never an earlier state as the state at `end`
        raise TL.NotKnownYet([{"name": ticker, "size": "/".join(stg.decision_sizes()), "known": res.known, "asked": int(end)}])
    nxt = XT.next_session(cal, end)[0]
    rows = []
    for od in res.book.orders:
        if od.kind != "MOO" or od.children or od.session != nxt:
            raise RuntimeError("book %s: %s: the model rests a %s %s for %s at %s's close - the trader places market-on-open orders for the next session only, so far" % (book.name, ticker, od.side, od.kind, XT.label_at(cal, od.session), XT.wall(end)))
        rows.append({"side": od.side, "type": "MOO", "level": None, "pct": None, "floor": None, "why": od.why, "children": []})
    return rows, res.book.pos > 1e-12


MIRROR = ".mirror"                                            # a paper book's mirror is named <book>.mirror: a folder of its own beside the book's, never a file under books/
MIRROR_COSTS = {"per_share": 0.005, "min": 1.0, "slip": 0.0}    # what the mirror charges itself when the book names no costs: IBKR's Fixed pricing on the paper account, no slippage (measured, not typed - agenda)


def is_mirror(book):
    return book.name.endswith(MIRROR)


def mirror_of(book):
    """THE MIRROR OF A PAPER OR LIVE BOOK (a sim is never added by itself, only beside a
    live or paper book): the same rule, list, slots, capital and repick, run by the sim with its OWN state (its own cash
    and positions, so the paths may part - that is how the gap with reality shows), paying the book's costs or IBKR's fixed pricing.
    None for a sim book: a mirror has no mirror."""
    if book.mode not in ("ibkr-paper", "ibkr-live"):
        return None
    return Book(name=book.name + MIRROR, rule=book.rule, res=book.res, list=dict(book.list), slots=book.slots, capital=book.capital, mode="sim", repick=book.repick,
                costs=dict(book.costs) if book.costs else dict(MIRROR_COSTS))


def with_mirrors(books):
    """Every book, each IBKR book followed by its mirror - the list the trader runs and the pane shows."""
    out = []
    for b in books:
        out.append(b)
        m = mirror_of(b)
        if m is not None:
            out.append(m)
    return out


def book_rules(path=None):
    """Each book's name and its rule as its file states them, nothing checked: what who-names-what reads (lines.kept_names). path: the books' folder (default the machine's)."""
    import paths
    folder = str(path or paths.BOOKS)
    for fn in sorted(os.listdir(folder)) if os.path.isdir(folder) else ():
        if fn.endswith(".json"):
            d = fileio.read_json(os.path.join(folder, fn))
            yield str(d.get("name") or fn[:-5]), d.get("rule")


def readers(kind, name):
    """THE BOOKS THAT READ A SAVED THING ("strategy", "mix" or "line", by its name), by their names: a book reads what its rule names, what that
    names, and so on, each found by name whenever it is read - so this is who names what (lines.kept_names, the one reader of it) followed
    from the thing to the books. A name nothing is saved under is read as well: what is saved there next is what the book trades. Every book
    with a file is a reader, a paused or a removed one too: the trader checks each of them at every round (load)."""
    import lines
    held = {}
    for who, what in lines.kept_names():
        held.setdefault(what, set()).add(who)
    seen, todo = {(kind, name)}, [(kind, name)]
    while todo:
        new = held.get(todo.pop(), set()) - seen
        seen |= new
        todo.extend(new)
    return sorted(n for k, n in seen if k == "book")


def refuse_if_read(things):
    """A change to any of `things` ([(kind, name)]) that a book reads, refused in words naming the thing and the books."""
    import lines
    for kind, name in things:
        by = readers(kind, name)
        if by:
            raise ValueError("%s is what %s trades by: it is changed only on the computer Orchard runs on - a copy of it under another name is yours to change"
                             % (lines.in_words(kind, name), " and ".join(lines.in_words("book", b) for b in by)))


def fill_books(old, new, named, saved=None):
    """THE BOOKS' NEW LOCATION FILLED (a format change is a new location, filled before the push): every book of the `old` folder written
    to the `new` one - a mix book as it stands; a book whose rule was a strategy's spec with the rule "saved:<name>", the saved strategy
    `named` gives it ({book: saved strategy}), the rest of it as it stands. Every book is checked in its new form before anything is
    written, and a book of a spec that `named` does not name is refused in words: the whole folder is written, or nothing. Safe to run
    twice. Returns the books written. Deleted in the change after it lands."""
    out = {}
    for fn in sorted(os.listdir(old)):
        if not fn.endswith(".json"):
            continue
        with open(os.path.join(old, fn), encoding="utf-8") as f:
            d = json.load(f)
        if not str(d.get("rule", "")).startswith((MIX_RULE, SAVED_RULE)):
            if d.get("name") not in named:
                raise ValueError("book %r: its rule %r is a strategy's spec - name the saved strategy it now trades (%s=<saved strategy>)" % (d.get("name"), d.get("rule"), d.get("name")))
            d = dict(d, rule=SAVED_RULE + named[d["name"]])
        validate(d, saved=saved)
        out[fn] = d
    os.makedirs(new, exist_ok=True)
    for fn, d in out.items():
        fileio.write_json(os.path.join(new, fn), d, indent=2)
    return sorted(out)


def load(path):
    """Every books/*.json under `path` -> [Book], validated; a broken file is a loud error, never a skipped book. A file may not
    define a mirror: mirrors come with their books (with_mirrors)."""
    out = []
    for fn in sorted(os.listdir(path)):
        if fn.endswith(".json"):
            out.append(validate(fileio.read_json(os.path.join(path, fn))))        # the server replaces a book's file whole as it is saved
    names = [b.name for b in out]
    if len(set(names)) != len(names):
        raise ValueError("two books share a name: %s" % sorted(n for n in names if names.count(n) > 1))
    for b in out:
        if is_mirror(b):
            raise ValueError("book %s: a mirror is not defined in a file - it comes with its paper or live book" % b.name)
    return out


def universe(book, at, names_of=None):
    """The names the rule runs on as of the moment `at` (nanoseconds). A constant list is itself; a rule list asks `names_of(book.list,
    at, book.res)` - the provider the trader injects (library/picks.py: the beta ranking over the book's candles ended by the moment), so
    this stays pure."""
    if "names" in book.list:
        return list(book.list["names"])
    if names_of is None:
        raise ValueError("book %s: a rule list needs a names provider" % book.name)
    names = list(names_of(book.list, at, book.res))
    if len(names) > int(book.list["top"]):
        raise ValueError("book %s: the provider gave %d names for top %d" % (book.name, len(names), int(book.list["top"])))
    return names


def is_pick_date(book, t, picked_on):
    """Does the list get re-picked at the close of `t`? never: only when nothing has been picked yet. quarterly: the first close of
    a new calendar quarter after the last pick. yearly: the first close of a new year."""
    if picked_on is None:
        return True
    if book.repick == "never":
        return False
    y0, m0 = int(picked_on[:4]), int(picked_on[5:7]); y1, m1 = int(t[:4]), int(t[5:7])
    if book.repick == "yearly":
        return y1 > y0
    if book.repick == "monthly":
        return (y1, m1) > (y0, m0)
    return (y1, (m1 - 1) // 3) > (y0, (m0 - 1) // 3)


def equity(state, marks):
    """Cash plus every position at its mark (`marks`: ticker -> last close); a position without a mark counts at its entry."""
    return state.cash + sum(p.qty * marks.get(p.ticker, p.entry) for p in state.positions.values())


def allocation(book, state, ticker, level, marks):
    """Whole shares for a buy at `level`: the slice is the book's CURRENT equity over its slots (gains compound), capped by the cash
    on hand; zero when every slot is held or the name is already held (no adding to a position)."""
    if ticker in state.positions or len(state.positions) >= book.slots or level is None or level <= 0:
        return 0
    slice_ = equity(state, marks) / book.slots
    qty = int(min(slice_, state.cash) // level)
    return max(0, qty)


class Halt(Exception):
    """The risk stage's refusal: the book stops, with the reason; its resting orders at the broker stay, nothing new goes out."""


class Late(Exception):
    """A DECISION PAST ITS WINDOW (2026-10-02: a book's first decision went out after the open it was for): orders
    decided at an instant belong to the first session opening after it; once that session has opened they are not sent - none is
    placed, the set placed before is replaced by nothing, and the book decides again at the next close. Not a halt: the book runs on."""


def open_for(decided, cal=None):
    """THE SESSION A NEXT-OPEN ORDER BELONGS TO (2026-10-03): the first session whose open is after the instant the order was decided
    (a cycle's close; a command's own moment) - written on every orders record ("for"), so the reconcile knows when the record's
    next-open orders are over."""
    cal = cal or _calendar()
    import exchange_time as XT
    return cal.session_of(XT.next_session(cal, decided)[0])[0]


def window(decided, at, cal=None):
    """THE RISK STAGE'S FIRST CHECK - an order belongs to its window: raises Late when a session opened between the instant the orders
    were decided (`decided`: a cycle's close; a command decides at its own moment, so it is never late) and the moment they go to the
    broker (`at`, the ledger's stamp - placed in the minute of an open is after its opening print)."""
    import exchange_time as XT
    cal = cal or _calendar()
    o = XT.next_session(cal, decided)[0]
    if o != XT.next_session(cal, XT.stamped(at))[0]:
        raise Late("decided at %s for the open of %s, which passed at %s; going out at %s - nothing is sent, the book decides again at the next close"
                   % (XT.wall(decided), XT.label_at(cal, o), XT.wall(o)[11:], at))


def risk(book, state, orders, marks, filled=()):
    """The veto layer over the whole book's orders for the next bar: long only (a sell must have its position, a buy must not);
    never more than `slots` positions; every buy paid from cash (no leverage); the quantities whole and positive. Returns the
    orders it lets through; raises Halt on a contradiction that means the state and the orders disagree."""
    out = []; cash = state.cash; held = set(state.positions); buys = 0
    rsell = {od.ticker: od.qty for od in orders if od.side == "SELL" and od.why == "resize"}   # A RESIZE SALE AT THE OPEN beside the exits (2026-09-29): an exit covers what surely remains
    for p in state.positions.values():
        if p.qty < 0:                                             # A SHORT IN A LONG-ONLY BOOK (2026-09-28): the ledger holds it because the broker did it; the book cannot keep it - halted until the account layer flattens it (flatten&book=..&ticker=..) and the book is resumed
            raise Halt("a short of %d %s: a long-only book cannot hold it - flatten it (the account layer) and resume" % (-p.qty, p.ticker))
    for od in orders:
        if od.qty <= 0 and od.type != "MOO":
            continue
        if od.coid and od.coid in filled:                          # ALREADY FILLED (2026-09-29): the intent keeps a filled entry's row - its children hang on it - a fact, not a new order
            out.append(od); continue
        if od.side == "SELL":
            if od.ticker not in held:
                raise Halt("a sell for %s with no position" % od.ticker)
            if od.why == "resize" and 0 < od.qty < state.positions[od.ticker].qty:
                out.append(od); continue                          # a resize takes part of the position (the capital command, 2026-09-28)
            if od.qty != state.positions[od.ticker].qty - rsell.get(od.ticker, 0):
                raise Halt("a sell for %s of %d shares against a position of %d%s" % (od.ticker, od.qty, state.positions[od.ticker].qty, (" less a resize sale of %d" % rsell[od.ticker]) if od.ticker in rsell else ""))
        elif od.side == "BUY":
            if od.ticker in held and od.why != "resize":          # a resize adds to a held position (the capital command, 2026-09-28)
                raise Halt("a buy for %s while it is held" % od.ticker)
            if od.why == "resize":                                # the held name's own slot; paid at the mark (a market order at the open has no level)
                cost = od.qty * float(marks.get(od.ticker) or 0)
                if cost > cash + 1e-9:
                    raise Halt("a resize buy for %s of %.2f against cash %.2f" % (od.ticker, cost, cash))
                cash -= cost; out.append(od); continue
            if len(held) + buys >= book.slots:
                continue                                          # no slot free: the buy waits (not a contradiction)
            cost = od.qty * (float(marks.get(od.ticker) or 0) if od.type == "MOO" else (od.level or 0))   # a market-on-open buy is paid at the mark (2026-09-30)
            if cost > cash + 1e-9:
                raise Halt("a buy for %s of %.2f against cash %.2f" % (od.ticker, cost, cash))
            cash -= cost; buys += 1
        else:
            raise Halt("an order that is neither a buy nor a sell: %r" % od.side)
        out.append(od)
    return out


def to_dict(x):
    return asdict(x)


def child_coid(coid, k, why):
    """The client id of an order's k-th child - the one form IBKR receives (ibkr_rows), the sim reports its fills under and the pane reads."""
    return "%s_c%d_%s" % (coid, k, str(why).replace("-", ""))


def ibkr_rows(od, fill=None):
    """THE ROWS IBKR GETS FOR ONE ORDER (2026-09-29, one definition for the adapter, the reconcile and the pane's verdict). The parent as
    the studied rule states it: a stop at a fixed price - a trail included, at the level the reader set at the close (IBKR's own trailing
    order moved inside the day, which the study never did: one level by the rule, another at IBKR, on 09-28); a market-on-open as MKT
    OPG; a market order as MKT DAY. Then its children, stops by parentId: a trail child at the parent's fill once known (`fill`: the study's entry-day stop is pct under the FILL), else its level, less its distance, never
    below its floor; a STP child at its level; a STP child with only a distance at its floor (none without one). `od` is an order dict
    as the ledger's orders record holds it (to_dict). A row: coid, side, type (STP | MKT), level, qty, tif, parent, why."""
    rows = []
    typ = od.get("type"); lvl = od.get("level")
    if typ in ("MOO", "MKT"):
        rows.append({"coid": od["coid"], "side": od["side"], "type": "MKT", "level": None, "qty": int(od["qty"]), "tif": "OPG" if typ == "MOO" else "DAY", "parent": None, "why": od.get("why", "")})
    else:
        rows.append({"coid": od["coid"], "side": od["side"], "type": "STP", "level": round(float(lvl), 2), "qty": int(od["qty"]), "tif": "GTC", "parent": None, "why": od.get("why", "")})
    for k, ch in enumerate(od.get("children") or []):
        cl = None
        if ch.get("type") == "TRAIL" and ch.get("pct") is not None:
            base = fill if fill is not None else (lvl if lvl is not None else od.get("mark"))   # A NEXT-OPEN BUY'S TRAIL GOES WITH IT (2026-10-03): under the close it was decided at until its fill is known, then moved under the fill
            if base is None:
                raise ValueError("%s: a next-open order's trail child needs the close it was decided at (mark)" % od["coid"])
            cl = float(base) * (1 - float(ch["pct"]))   # under the fill once it is known (2026-09-29: a buy filled on a gap over the close it was decided at - the study's stop sits under the fill, not under that close)
            if ch.get("floor") is not None:
                cl = max(cl, float(ch["floor"]))
        elif ch.get("type") == "STP" and ch.get("level") is not None:
            cl = float(ch["level"])
        elif ch.get("type") == "STP" and ch.get("pct") is not None and ch.get("floor") is not None:
            cl = float(ch["floor"])
        if cl is None:
            continue
        rows.append({"coid": child_coid(od["coid"], k, ch.get("why", "")), "side": "SELL", "type": "STP", "level": round(cl, 2), "qty": int(ch.get("qty", od["qty"])), "tif": "GTC", "parent": od["coid"], "why": str(ch.get("why", ""))})
    return rows


def matcher_order(od):
    """WHAT RESTS AT IBKR, AS THE MATCHER'S ORDER (2026-10-02, the mirror on the matcher): the parent and children ibkr_rows sends - a
    market-on-open (MKT OPG), a market order (MKT DAY), any other parent a stop at its level to the cent; a trail child a stop under the
    parent's fill by its distance, never below its floor (a next-open parent's too, 2026-10-03); a stop child at its level, or
    at its floor when it has only a distance; any other child nothing. `od` an order dict as the ledger holds it (to_dict)."""
    import matcher as M
    typ = od.get("type"); lvl = od.get("level")
    kids = []
    for ch in od.get("children") or []:
        why = ch.get("why", "")
        if ch.get("type") == "TRAIL" and ch.get("pct") is not None:
            kids.append(M.Child("SELL", "STP", scale=1 - float(ch["pct"]), floor=(float(ch["floor"]) if ch.get("floor") is not None else None), why=why))
        elif ch.get("type") == "STP" and ch.get("level") is not None:
            kids.append(M.Child("SELL", "STP", level=float(ch["level"]), why=why))
        elif ch.get("type") == "STP" and ch.get("pct") is not None and ch.get("floor") is not None:
            kids.append(M.Child("SELL", "STP", level=float(ch["floor"]), why=why))
    if typ in ("MOO", "MKT"):
        return M.Order(od["side"], typ, None, qty=float(od["qty"]), why=od.get("why", ""), tif="DAY" if typ == "MKT" else "GTC", children=tuple(kids))
    return M.Order(od["side"], "STP", round(float(lvl), 2), qty=float(od["qty"]), why=od.get("why", ""), children=tuple(kids))


def _view_qty(view, ticker):
    p = (view.get("positions") or {}).get(ticker)
    return int(p.get("qty", 0)) if isinstance(p, dict) else int(p or 0)


def broker_verdict(resting, held, view, cash=None, recorded=None, judged=()):
    """WHAT THE BOOK EXPECTS AGAINST WHAT THE BROKER SAYS (2026-09-26): for every order the ledger placed for the next bar (the
    parents and their children, by client id), the broker's word - resting with its status, filled (the quantity and average
    price on IBKR's order row, the time from its execution when listed), or MISSING; for every position at the broker, whether
    the book holds it or what was traded today explains it (the book records a fill at its cycle, after the close); a position
    the book holds that the broker does not is MISSING too. WHAT WAS TRADED TODAY per name = the filled quantities on IBKR's order
    rows (the live snapshot - the first real read, 2026-09-25, had the row Filled while the executions feed still answered empty)
    plus any execution whose order is no longer listed. Pure: `resting` is the ledger's orders record (dicts), `held`
    {ticker: qty} from the book's state, `view` the adapter's view(). ok = nothing missing and nothing unknown. With `cash` (the
    ledger's) and `recorded` (the ledger's fill records of today), equity_now = that cash, less today's buys at IBKR the ledger has
    not recorded yet, plus today's sells it has not, plus every position at IBKR's own mark - the BOOK's equity now, before today's
    fees (the account's net liquidation is the account's: $1M of paper money against a $100k book, 2026-09-26); None when a
    position has no mark. Fills enter the ledger as they arrive, so the unrecorded part is at most a round's worth."""
    orders = view.get("orders", [])
    by_coid = {o.get("coid", ""): o for o in orders}
    fills = view.get("fills", [])
    traded = {}                                                   # (ticker, side) -> quantity traded today
    value = {}                                                    # (ticker, side) -> dollars traded today
    for o in orders:
        if o.get("filled"):
            k = (o.get("ticker", ""), o.get("side", ""))
            traded[k] = traded.get(k, 0) + int(o["filled"]); value[k] = value.get(k, 0.0) + int(o["filled"]) * float(o.get("avg") or 0.0)
    for f in fills:
        if f.get("coid") not in by_coid and f.get("qty"):
            k = (f.get("ticker", ""), f.get("side", ""))
            traded[k] = traded.get(k, 0) + int(f["qty"]); value[k] = value.get(k, 0.0) + int(f["qty"]) * float(f.get("price") or 0.0)
    lines = []
    for o in resting:
        coid = o.get("coid", "")
        rows = [(r["coid"], r) for r in ibkr_rows(o, fill=next((float(f["price"]) for f in (recorded or []) if f.get("coid") == o["coid"] and f.get("side") == "BUY"), None))]   # the rows IBKR holds for it (one definition, 2026-09-29; a trail child under the fill once recorded)
        for cid, rec in rows:
            n0 = len(lines)
            if rec["parent"] is not None and rec["parent"] in judged:   # THE ENTRY DAY READ (2026-09-29): the buy filled at its level, not the open - its children are off for the day, the close judges
                lines.append({"coid": cid, "expected": "SELL %d STP @ %.2f (%s)" % (rec["qty"], rec["level"], rec["why"]), "ibkr": "off today - the buy filled at its level, the close judges (the study's rule)", "state": "judged",
                              "ticker": o.get("ticker", ""), "side": "SELL", "why": rec["why"]})
                continue
            level = rec.get("level")
            expected = "%s %s %s%s%s" % (rec["side"], rec["qty"], rec["type"] + (" OPG" if rec.get("tif") == "OPG" else ""), (" @ %.2f" % level) if level is not None else "", (" (%s)" % rec["why"]) if rec.get("why") else "")
            at = by_coid.get(cid)
            f = [x for x in fills if x.get("coid") == cid and x.get("qty")]
            when = (" at " + f[-1].get("at", "")) if f else ""
            if at is not None and at.get("filled"):
                st = str(at.get("status", ""))
                lines.append({"coid": cid, "expected": expected, "ibkr": "filled %d @ %.4f%s%s" % (at["filled"], at.get("avg") or 0.0, when, "" if st.lower() == "filled" else " (%s)" % st),
                              "state": "filled" if st.lower() == "filled" else "resting"})
            elif at is not None:
                st = str(at.get("status", ""))
                lines.append({"coid": cid, "expected": expected, "ibkr": st, "state": "resting" if st.lower() in ("submitted", "presubmitted", "pendingsubmit") else "other"})
            elif f:
                q = sum(x["qty"] for x in f)
                px = sum(x["qty"] * x["price"] for x in f) / q
                lines.append({"coid": cid, "expected": expected, "ibkr": "filled %d @ %.4f%s" % (q, px, when), "state": "filled"})
            else:
                lines.append({"coid": cid, "expected": expected, "ibkr": "MISSING at IBKR", "state": "missing"})
            for l in lines[n0:]:
                l["ticker"] = o.get("ticker", ""); l["side"] = str(rec.get("side", "")).upper(); l["why"] = str(rec.get("why", ""))
    for l in lines:                                                   # A SPENT EXIT (2026-09-29): a SELL cancelled or gone whose sibling exit for the name filled (IBKR cancels the pair), or whose name the book no longer holds, is not a fault
        if l["side"] != "SELL" or l["state"] not in ("other", "missing"):
            continue
        twin = next((x for x in lines if x is not l and x.get("ticker") == l["ticker"] and x.get("side") == "SELL" and x["state"] == "filled"), None)
        if twin is not None:
            l["ibkr"] = "%s - its pair filled (%s)" % ("cancelled by IBKR" if l["state"] == "other" else "gone", twin.get("why", "")); l["state"] = "spent"
        elif l["state"] == "missing" and held.get(l["ticker"], 0) <= 0 and not _view_qty(view, l["ticker"]):
            l["ibkr"] = "gone - nothing held to sell"; l["state"] = "spent"   # held on neither side (a position bought today rests at IBKR before the book's cycle records it: its child missing is a fault)
    plines = []
    for tk, p in (view.get("positions") or {}).items():
        bought = traded.get((tk, "BUY"), 0)
        sold = traded.get((tk, "SELL"), 0)
        q = p.get("qty", 0) if isinstance(p, dict) else p
        if tk in held and held[tk] == q:
            plines.append({"ticker": tk, "qty": q, "ibkr": "held, as the book has it", "state": "held"})
        elif held.get(tk, 0) + bought - sold == q:
            plines.append({"ticker": tk, "qty": q, "ibkr": "filled today - the book records it at its cycle, after the close", "state": "filled"})
        else:
            plines.append({"ticker": tk, "qty": q, "ibkr": "UNKNOWN to the book (held %s, today bought %d sold %d)" % (held.get(tk, 0), bought, sold), "state": "unknown"})
    for tk, q in held.items():
        if tk not in (view.get("positions") or {}):
            sold = traded.get((tk, "SELL"), 0)
            plines.append({"ticker": tk, "qty": q, "ibkr": ("sold today - the book records it at its cycle" if sold == q else "MISSING at IBKR"), "state": "filled" if sold == q else "missing"})
    ok = all(l["state"] in ("filled", "resting", "spent", "judged") for l in lines) and all(l["state"] in ("held", "filled") for l in plines)
    equity_now = None
    if cash is not None:
        seen = {}                                                 # (ticker, side) -> dollars the ledger already holds for today
        for r in recorded or []:
            k = (r.get("ticker", ""), r.get("side", ""))
            seen[k] = seen.get(k, 0.0) + int(r.get("qty", 0)) * float(r.get("price", 0.0))
        unrecorded = {k: max(0.0, v - seen.get(k, 0.0)) for k, v in value.items()}
        equity_now = float(cash) - sum(v for (tk, sd), v in unrecorded.items() if sd == "BUY") + sum(v for (tk, sd), v in unrecorded.items() if sd == "SELL")
        for tk, p in (view.get("positions") or {}).items():
            if not isinstance(p, dict) or p.get("mark") is None:
                equity_now = None; break
            equity_now += p["qty"] * p["mark"]
    return {"orders": lines, "positions": plines, "ok": ok, "equity_now": (round(equity_now, 2) if equity_now is not None else None)}


def _selftest():
    ok = True
    def chk(name, cond, note=""):
        nonlocal ok
        ok = ok and bool(cond)
        print(("PASS " if cond else "FAIL "), name, note)
    import scratch
    from pathlib import Path
    import saved_strategies as _ss
    was_saved = _ss.PATH
    _ss.PATH = Path(scratch.folder(prefix="books-rig-")) / "strategies.json"   # the rig's own saved strategies: a book names one
    for nm_, r_ in rig_saved().items():
        _ss.save(nm_, r_, machine=False)
    try:
        _readers_rig(chk)
        ok = _rigs(chk) and ok
    finally:
        _ss.PATH = was_saved
    print("RESULT:", "ALL PASS" if ok else "FAILURES")
    return ok


def rig_turn(src, entry="next_open", exit_="next_open"):
    """A rig's rule: buy when the swings `src` turns up, sell when it turns down."""
    return {"buy": [{"when": {"src": src, "what": "upturn"}, "exec": entry}], "sell": [{"when": {"src": src, "what": "downturn"}, "exec": exit_}]}


def rig_saved():
    """THE RIGS' SAVED STRATEGIES (this one's and the trader's): a saved strategy is its rule and its spec."""
    import rules as _rl

    def rec(rule):
        return {"rule": rule, "spec": _rl.encode(rule)}
    short_ = {"sell": [{"when": {"src": "swingswig:2~s/1D", "what": "downturn"}, "exec": "next_open", "act": "enter"}], "buy": [{"when": {"src": "swingswig:2~s/1D", "what": "upturn"}, "exec": "next_open", "act": "leave"}]}
    return {"turn": rec(rig_turn("swingswig:2~s/1D")), "turn weekly": rec(rig_turn("swingsclwig20:4~s/1W")), "turn closes weekly 2": rec(rig_turn("swingsclwig20:2~s/1W")),
            "turn at the close": rec(rig_turn("swingswig:2~s/1D", "at_close", "at_close")), "turn short": rec(short_), "turn on the chart's candles": rec(rig_turn("swingswig:2")),
            "turn on a universe": rec(dict(rig_turn("swingswig:2~s/1D"), universe={"list": ["ACME@2018-01-02"]}, slots=1))}


@contextlib.contextmanager
def rig_read():
    """THE RIGS' KEPT WORK AROUND TWO BOOKS, in a folder of its own: this process's stores stand there while the block runs -> (the folder, {(kind, name):
    the books that read it}). One book trades a strategy reading a line over another line, a line the program ships and a line named in a
    basket's packed recipe; one trades a mix of a sleeve reading a line; one names a mix nothing is saved under; beside them a line, a strategy and a mix no book reads."""
    import dataset_query as dq
    import lines
    import paths
    import rules as RL
    import saved_strategies as SS
    import scratch
    import selection as SEL
    from pathlib import Path
    home = Path(scratch.folder(prefix="orchard-read-"))
    (home / "books").mkdir()
    line = lambda spec, words: {"spec": spec, "words": words, "holes": [{"hole": "n", "words": "candles", "usual": 5}]}
    basket = "~g" + SEL.packed({"g": "basket", "set": "sp500", "line": "$packed:3", "res": dq.SIZE, "per": 2})

    def reading(*srcs):
        rows = [{"src": s, "what": "above", "obj": {"num": 0}} for s in srcs]
        rule = {"buy": [{"while": rows, "exec": "next_open"}], "sell": [{"while": rows[:1], "exec": "next_open"}]}
        return {"rule": rule, "spec": RL.encode(rule)}
    mix = lambda name: {"sleeves": [{"name": name, "allocation": 1}], "reset": "never", "borrowing": 0}
    fileio.write_json(home / "lines.json", {"lines": {"deep": line("sum:{n}(flow)", "deep"), "over": line("$deep:{n}~/~close", "over"), "packed": line("ret:{n}(open)", "packed"),
                                                      "slept": line("ret:{n}(high)", "slept"), "free": line("ret:{n}(low)", "free")}, "removed": []}, indent=1)
    fileio.write_json(home / "strategies.json", {"traded": reading("$over:5", "$dollarvol:20", "rank" + basket + "(ret:21)"), "a sleeve": reading("$slept:5"), "loose": reading("$free:5")}, indent=1)
    fileio.write_json(home / "mixes.json", {"traded mix": mix("a sleeve"), "loose mix": mix("loose")}, indent=1)
    for name, rule in (("one", SAVED_RULE + "traded"), ("two", MIX_RULE + "traded mix"), ("three", MIX_RULE + "not saved yet")):
        fileio.write_json(home / "books" / (name + ".json"), {"name": name, "rule": rule, "capital": 1000}, indent=1)
    read = {("strategy", "traded"): ["one"], ("line", "over"): ["one"], ("line", "deep"): ["one"], ("line", "packed"): ["one"], ("line", "dollarvol"): ["one"],
            ("mix", "traded mix"): ["two"], ("strategy", "a sleeve"): ["two"], ("line", "slept"): ["two"], ("mix", "not saved yet"): ["three"]}
    was = lines.PATH, SS.PATH, paths.MIXES, paths.BOOKS
    lines.PATH, SS.PATH, paths.MIXES, paths.BOOKS = home / "lines.json", home / "strategies.json", home / "mixes.json", home / "books"
    try:
        yield home, read
    finally:
        lines.PATH, SS.PATH, paths.MIXES, paths.BOOKS = was


def _readers_rig(chk):
    """WHAT A BOOK READS, found by who names what, against what the one resolver opens when the books' rules are read."""
    import indicators as I
    import lines
    import mix as MX
    import saved_strategies as SS
    with rig_read() as (_home, read):
        every = [("strategy", n) for n in SS.every()] + [("mix", n) for n in MX.every()] + [("line", k) for k in lines.table()] + [("mix", "not saved yet")]
        got = {x: readers(*x) for x in every}
        chk("A SAVED THING SAYS WHICH BOOKS READ IT: the strategy a book trades, its mix and the mix's sleeve, a line each of them reads, a line under that line, a shipped one, one packed in a basket's recipe, and a name a book names before anything is saved "
            "under it; every other kept thing (%d) says none" % (len(got) - len(read)), {x: b for x, b in got.items() if b} == read and len(got) > len(read) + 2, {x: b for x, b in got.items() if b != read.get(x, [])})

        class _Opened(dict):
            def __getitem__(self, k):
                opened.add(k)
                return dict.__getitem__(self, k)
        opened, was = set(), lines.table
        table = _Opened(was())
        lines.table = lambda *a, **k: table
        try:
            for name in ("traded", "a sleeve"):
                I.resolve(SS.every()[name]["spec"])
        finally:
            lines.table = was
        chk("...AND THE LINES ARE THE ONES THE RESOLVER OPENS as it reads the two traded rules, no more and no fewer", opened == {n for k, n in read if k == "line"}, sorted(opened))


def _rigs(chk):
    ok = True
    _chk = chk

    def chk(name, cond, note=""):
        nonlocal ok
        ok = ok and bool(cond)
        _chk(name, cond, note)
    good = {"name": "gamma", "rule": SAVED_RULE + "turn", "res": "1D", "list": {"names": ["ACME"]}, "slots": 1, "capital": 100000}
    b = validate(good)
    chk("a valid book: a saved rule (buy when the swings turn up, sell when they turn down) on ACME at a day's candle, one slot, sim by default, never re-picked", b.mode == "sim" and b.repick == "never" and b.slots == 1 and b.res == good["res"] and b.saved == "turn")
    wk_book = dict(good, rule=SAVED_RULE + "turn weekly", res="1W")
    chk("a weekly book naming the saved rule on the closes with a wiggle over the last 20 candles: valid", validate(wk_book).res == wk_book["res"])
    bad = [(dict(good, extra=1), "unknown keys"), (dict(good, mode="live"), "mode"), (dict(good, rule=SAVED_RULE + "turn at the close"), "next open only"), (dict(good, rule=SAVED_RULE + "turn short"), "long only"),
           (dict(good, rule="smacross50:200~xnext_open/next_open"), "a book names a saved strategy"), (dict(good, rule=SAVED_RULE + "no such"), "no saved strategy named 'no such'"),
           (dict(good, rule=SAVED_RULE + "turn on the chart's candles"), "reads the chart's candles"), (dict(good, rule=SAVED_RULE + "turn on a universe"), "carries a universe"),
           (dict(good, res="15m"), "res"), ({k: v for k, v in good.items() if k != "res"}, "missing"), (dict(good, list={"names": []}), "list.names"),
           (dict(good, list={"rule": "beta", "universe": "sp500macro", "top": 20, "window": 252}), "repick cadence"), (dict(good, name="../x"), "plain word"), ({k: v for k, v in good.items() if k != "capital"}, "missing")]
    said_bad = []
    for d, words in bad:
        try:
            validate(d)
            said_bad.append((d, "accepted"))
        except ValueError as e:
            if words not in str(e):
                said_bad.append((d, str(e)))
    chk("refused loudly, each in its words: an unknown key, a bad mode, lines at the close (not placed on the engine yet), a short side, A SWING SPEC FOR A RULE (a book names a saved strategy), a saved strategy that is not there, a row on the chart's candles, a universe of its own, an intraday candle, no candle size, an empty list, a rule list with no cadence, a path as a name, a missing capital",
        not said_bad, said_bad)
    # A PAPER BOOK IS LONG ONLY, FOR A RULE TOO: a mix book's sleeve whose rule sells short or buys back is refused in words where the book reads
    # its sleeves (mixbook.definition); the same rule long only is taken
    import mixbook as _mb
    import rules as _rl
    ab_, bl_ = {"src": "close~s/1D", "what": "above", "obj": {"src": "sma:20~s/1D"}}, {"src": "close~s/1D", "what": "below", "obj": {"src": "sma:20~s/1D"}}
    long_r = {"buy": [{"while": [ab_], "exec": "next_open"}], "sell": [{"while": [bl_], "exec": "next_open"}], "universe": {"list": ["ACME@2018-01-02"]}, "slots": 1}
    short_r = {"sell": [{"while": [bl_], "exec": "next_open", "act": "enter"}], "buy": [{"while": [ab_], "exec": "next_open", "act": "leave"}], "universe": {"list": ["ACME@2018-01-02"]}, "slots": 1}
    mbook = Book(name="mx", rule="mix:m", res="", list={}, slots=0, capital=100000.0)
    said_mb = []
    for r_ in (long_r, short_r):
        try:
            d_ = _mb.definition(mbook, mixes={"m": {"sleeves": [{"name": "s", "allocation": 1.0}], "reset": "never", "borrowing": 0.0}}, saved={"s": {"spec": _rl.encode(r_)}}, names_of=lambda u: list(u["list"]))
            said_mb.append(len(d_["sleeves"]))
        except ValueError as e:
            said_mb.append(str(e))
    chk("A PAPER BOOK IS LONG ONLY, FOR A RULE TOO: a sleeve whose rule buys and sells what it holds is taken; one that sells short (and buys back) is refused naming the sleeve, the line and its act",
        said_mb[0] == 1 and isinstance(said_mb[1], str) and "the sleeve 's'" in said_mb[1] and "buy line 1 buys back all that is short" in said_mb[1] and "long only" in said_mb[1], said_mb)
    group_r = {"buy": [{"while": [ab_], "exec": "next_open"}], "sell": [{"while": [{"src": "group:value", "what": "below", "obj": {"src": "group:value", "take": "highest", "since": "entry", "add": {"k": -0.1, "src": "group:value", "take": "highest", "since": "entry"}}}], "exec": "next_open"}]}
    own_r = {"buy": [{"while": [ab_], "exec": "next_open"}], "sell": [{"while": [{"src": "position:value", "what": "below", "obj": {"num": 90}}], "exec": "next_open"}]}
    names_r = {"buy": [{"while": [ab_, {"src": "group:names", "what": "below", "obj": {"num": 1}}], "exec": "next_open"}], "sell": [{"while": [{"src": "position:value", "what": "below", "obj": {"num": 90}}], "exec": "next_open"}]}
    try:
        long_only_rule("mx", "the sleeve %r" % "s", names_r)
        said_nm = None
    except ValueError as e:
        said_nm = str(e)
    chk("...A RULE READING THE NAMES THE GROUP'S POSITION HOLDS is refused for a paper book in the same words as its value, naming the sleeve",
        isinstance(said_nm, str) and "the sleeve 's'" in said_nm and "position of a group" in said_nm, said_nm)
    said_g = []
    for r_ in (group_r, own_r):
        try:
            long_only_rule("mx", "the sleeve %r" % "s", r_)
            said_g.append(None)
        except ValueError as e:
            said_g.append(str(e))
    chk("...A RULE READING A GROUP'S POSITION is refused for a paper book in words, naming the sleeve; its own position's value is the book's own name's, taken",
        isinstance(said_g[0], str) and "the sleeve 's'" in said_g[0] and "position of a group" in said_g[0] and said_g[1] is None, said_g)
    # THE MODEL AT A CLOSE IS THE ENGINE'S RUN AT THAT CLOSE (2026-10-02, step 4): a weekly book on the closes, at every third close of
    # a 700-session tape - what alpha says rests and whether it holds = what the full run held at that close and filled at the next open
    import math, random
    import simulate as _S, timeline as _TL
    import exchange_time as _XT
    cal_ = _calendar()
    rg_ = random.Random(5); px_ = 80.0; bars_ = []; k0_ = cal_.index("2023-01-03")
    for i in range(700):                                          # a trend that turns every few months under daily noise: the weekly swings trade on it
        o = px_ * (1 + rg_.gauss(0, 0.007)); c = o * (1 + 0.02 * math.sin(i / 11.0) + rg_.gauss(0, 0.012))
        bars_.append({"date": cal_.dates[k0_ + i], "o": o, "h": max(o, c) * (1 + abs(rg_.gauss(0, 0.005))), "l": min(o, c) * (1 - abs(rg_.gauss(0, 0.005))), "c": c}); px_ = c
    # (f) THE RUN'S WORD AND THE MODEL'S: a run's known-through reaches the moment asked exactly when alpha answers at it - T's 1-day record
    # holding the day asked 4 min 25 s short of its end (alpha raises NotKnownYet, never the state of the close before), then past it
    bf_ = validate({"name": "f", "rule": SAVED_RULE + "turn", "res": "1D", "list": {"names": ["T"]}, "slots": 1, "capital": 100000})
    stf_ = model(bf_, "T")
    df_ = bars_[100]["date"]; ef_ = _XT.stretch(cal_, df_, df_)[1]
    seenf_ = []
    for af_ in (ef_ - 265 * 10 ** 9, ef_ + 60 * 10 ** 9):
        srcf_ = _TL.TapeSource.of_records({"T": [_TL.rig_asked_rows(_XT.size_named(1, "day"), bars_[:101], af_, df_)]})
        kn_ = _S.run(stf_, "T", _TL.Truncated(srcf_, cal_, ef_), cal_, unclear=stf_.ex.matcher_unclear, until=ef_).known
        try:
            alpha(bf_, "T", srcf_, ef_, cal_)
            ans_ = True
        except _TL.NotKnownYet:
            ans_ = False
        seenf_.append((kn_ >= ef_, ans_))
    chk("(f) THE RUN SAYS HOW FAR IT IS DECIDED: known-through >= the moment asked exactly when alpha answers - asked short of the day's end not known (NotKnownYet), past it answered",
        seenf_ == [(False, False), (True, True)], str(seenf_))
    for wk_rule, wk_res, every in ((SAVED_RULE + "turn closes weekly 2", "1W", 1), (SAVED_RULE + "turn", "1D", 3)):
        bw = validate({"name": "w", "rule": wk_rule, "res": wk_res, "list": {"names": ["T"]}, "slots": 1, "capital": 100000})
        stg_ = model(bw, "T")
        src_ = _TL.TapeSource({"T": [(_XT.size_named(1, "day"), bars_)]})
        full_ = _S.run(stg_, "T", src_, cal_, unclear=stg_.ex.matcher_unclear)
        bad_, n_rows, n_held = [], 0, 0
        for k in range(60, len(bars_) - 1, every):
            t_ = bars_[k]["date"]; nx = bars_[k + 1]["date"]
            rows_, held_ = alpha(bw, "T", src_, _XT.stretch(cal_, t_, t_)[1], cal_)
            pos_ = sum(f["qty"] if f["side"] == "BUY" else -f["qty"] for f in full_.fills if f["t_end"] <= _XT.stretch(cal_, t_, t_)[1])
            want_ = [(f["side"], f["why"]) for f in full_.fills if f["session"] == cal_.open(nx) and f["t"] == cal_.open(nx)]
            got_ = [(r["side"], r["why"]) for r in rows_]
            n_rows += len(rows_); n_held += held_
            if got_ != want_ or held_ != (pos_ > 1e-12):
                bad_.append((t_, got_, want_, held_, pos_))
        chk("THE MODEL AT A DAY'S END IS THE ENGINE'S RUN AT THAT MOMENT (%s, %s): at %d trading days' ends alpha's resting orders are the full run's fills at the next open and its holding the run's position then (%d orders, held at %d of them, %d trades in the run)"
            % (wk_res, wk_rule, len(range(60, len(bars_) - 1, every)), n_rows, n_held, sum(1 for f in full_.fills if f["side"] == "SELL")),
            not bad_ and n_rows >= 5 and n_held >= 5, str(bad_[:2]))
    # A HAND WEEKLY BOOK NAMING A SAVED RULE GIVES THE ORDERS THE HAND COMPUTES: the swings on the weekly closes at 10 %; each week's
    # sessions at one price, so a week's close is its price and the next week's open the next price
    import datetime as _dt
    import saved_strategies as _ss_
    _ss_.save("turn weekly 10 %", {"rule": rig_turn("swingscl:10~s/1W"), "spec": _rl.encode(rig_turn("swingscl:10~s/1W"))}, machine=False)
    wk_px = [100.0, 100.0, 90.0, 100.0, 120.0, 105.0, 105.0, 105.0]   # the low 90 is confirmed up at week 3's close (100 >= 99), the high 120 down at week 5's (105 <= 108)
    days_h, k_ = [], cal_.index("2023-01-09")
    while True:
        d_ = cal_.dates[k_]
        w_ = (_dt.date.fromisoformat(d_) - _dt.date(2023, 1, 9)).days // 7
        if w_ >= len(wk_px):
            break
        days_h.append({"date": d_, "o": wk_px[w_], "h": wk_px[w_], "l": wk_px[w_], "c": wk_px[w_]})
        k_ += 1
    src_h = _TL.TapeSource({"T": [(_XT.size_named(1, "day"), days_h)]})
    bh = validate({"name": "hand", "rule": SAVED_RULE + "turn weekly 10 %", "res": "1W", "list": {"names": ["T"]}, "slots": 1, "capital": 100000})
    by_week = {}
    for w_ in range(1, len(wk_px) - 1):
        last_ = [d for d in days_h if (_dt.date.fromisoformat(d["date"]) - _dt.date(2023, 1, 9)).days // 7 == w_][-1]["date"]
        rows_h, held_h = alpha(bh, "T", src_h, _XT.stretch(cal_, last_, last_)[1], cal_)
        by_week[w_] = ([(r["side"], r["type"], r["why"]) for r in rows_h], held_h)
    want_h = {1: ([], False), 2: ([], False), 3: ([("BUY", "MOO", "entry")], False), 4: ([], True), 5: ([("SELL", "MOO", "signal")], True), 6: ([], False)}
    chk("A HAND WEEKLY BOOK NAMING A SAVED RULE (buy when the swings on the weekly closes at 10 % turn up, sell when they turn down, the next open): at each week's end the orders the hand computes - the buy after week 3's close, the sale after week 5's, held between",
        by_week == want_h, by_week)
    beta = validate({"name": "beta20", "rule": SAVED_RULE + "turn", "res": "1D", "list": {"rule": "beta", "universe": "sp500macro", "top": 20, "window": 252}, "slots": 20, "capital": 100000, "repick": "quarterly"})
    import exchange_time as _XT
    at_ = _XT.et("2026-09-25", "00:00")                                                # the moment 2026-09-24's candle is complete
    asked_ = []
    chk("universe: a constant list is itself; a rule list asks the provider as of the moment at the book's candle size and refuses more names than top",
        universe(b, at_) == ["ACME"] and universe(beta, at_, lambda L, at, res: asked_.append((at, res)) or ["A", "B"]) == ["A", "B"] and asked_ == [(at_, "1D")])
    try:
        universe(beta, at_, lambda L, at, res: ["X"] * 21); chk("too many names refused", False)
    except ValueError:
        chk("too many names refused", True)
    chk("pick dates: nothing picked -> pick; never -> not again; quarterly -> the first close of a new quarter; yearly -> of a new year",
        is_pick_date(b, "2026-01-05", None) and not is_pick_date(b, "2027-01-05", "2026-01-05") and is_pick_date(beta, "2026-04-01", "2026-03-31") and not is_pick_date(beta, "2026-03-31", "2026-01-02")
        and is_pick_date(validate(dict(asdict(beta), repick="yearly")), "2027-01-04", "2026-12-31") and not is_pick_date(validate(dict(asdict(beta), repick="yearly")), "2026-12-31", "2026-01-02"))
    st = BookState(name="beta20", cash=50000.0, positions={"A": Position("A", 100, 200.0, "2026-09-01")})
    marks = {"A": 250.0}
    chk("equity = cash + positions at their marks: 50,000 + 100 x 250 = 75,000", abs(equity(st, marks) - 75000) < 1e-9)
    chk("allocation: the slice is equity / slots (75,000 / 20 = 3,750) in whole shares at the level (3,750 / 40 = 93), capped by cash, zero for a held name or a full book",
        allocation(beta, st, "B", 40.0, marks) == 93 and allocation(beta, st, "A", 40.0, marks) == 0 and allocation(validate(dict(asdict(beta), slots=1)), st, "B", 40.0, marks) == 0
        and allocation(beta, BookState(name="x", cash=100.0, positions={"A": Position("A", 100, 200.0, "d")}), "B", 40.0, marks) == 2)
    buy = Order("B", "BUY", "STP", 40.0, 93, "turn"); sell = Order("A", "SELL", "TRAIL", 240.0, 100, "trail")
    chk("risk lets a buy paid from cash and a sell of the whole position through", risk(beta, st, [buy, sell], marks) == [buy, sell])
    import exchange_time as _XTw
    calw = _calendar(); thu = calw.close("2026-10-01")
    def late(decided, at):
        try:
            window(decided, at, calw); return False
        except Late:
            return True
    fri = calw.close("2026-10-02")
    chk("THE WINDOW: decided at Thursday 10-01's close - in time after the close (16:30) and before Friday's open (09:29:59); late in the open's minute (09:30:00) and after (09:50, the 2026-10-02 first cycle); decided at Friday's close, in time on Saturday, late on Monday 09:31",
        (not late(thu, "20261001-16:30:00")) and (not late(thu, "20261002-09:29:59")) and late(thu, "20261002-09:30:00") and late(thu, "20261002-09:50:00")
        and (not late(fri, "20261003-12:00:00")) and late(fri, "20261005-09:31:00"))
    try:
        window(calw.close("2026-10-02"), "20261005-09:31:00", calw); chk("decided Friday, going out Monday 09:31: late", False)
    except Late as ex:
        chk("decided Friday, going out Monday 09:31: late, and the word names the open it was for", "2026-10-05" in str(ex), str(ex))
    try:
        risk(beta, BookState(name="x", cash=1000.0, positions={}), [Order("A", "BUY", "MOO", None, 30, "turn")], {"A": 50.0}); chk("a market-on-open buy is paid at the mark: 30 x 50 against 1,000 is a halt", False)
    except Halt as ex:
        chk("a market-on-open buy is paid at the mark: 30 x 50 against 1,000 is a halt", "1500.00 against cash 1000.00" in str(ex), str(ex))
    chk("a market-on-open buy within the cash passes", len(risk(beta, BookState(name="x", cash=1000.0, positions={}), [Order("A", "BUY", "MOO", None, 10, "turn")], {"A": 50.0})) == 1)
    stH = BookState(name="x", cash=1000.0, positions={"A": Position("A", 10, 50.0, "t")}); odH = Order("A", "BUY", "STP", 50.0, 10, "turn", coid="x_A_1_turn")
    chk("a buy already filled (its id among the fills) passes through as a fact while the name is held - the intent keeps it for its children", risk(beta, stH, [odH], {"A": 50.0}, filled={"x_A_1_turn"}) == [odH])
    try:
        risk(beta, stH, [odH], {"A": 50.0}); chk("the same buy not among the fills is a buy while held: a halt", False)
    except Halt as ex:
        chk("the same buy not among the fills is a buy while held: a halt", "while it is held" in str(ex))
    halts = 0
    for bad_o in ([Order("Z", "SELL", "STP", 1.0, 5, "trail")], [Order("A", "BUY", "STP", 1.0, 5, "turn")], [Order("A", "SELL", "STP", 1.0, 50, "trail")], [Order("B", "BUY", "STP", 40.0, 5000, "turn")], [Order("B", "SHORT", "STP", 40.0, 5, "x")]):
        try:
            risk(beta, st, bad_o, marks); print("FAIL let through", bad_o)
        except Halt:
            halts += 1
    chk("risk halts: a sell with no position, a buy while held, a partial sell, a buy beyond cash (leverage), a side that is neither", halts == 5)
    try:
        risk(beta, BookState(name="x", cash=1000.0, positions={"A": Position("A", -60, 55.0, "d")}), [], marks); chk("a short position halts the book before any order is looked at, naming it", False)
    except Halt as ex:
        chk("a short position halts the book before any order is looked at, naming it", "short of 60 A" in str(ex) and "flatten" in str(ex), str(ex))
    full = BookState(name="one", cash=1000.0, positions={"A": Position("A", 1, 1.0, "d")})
    chk("risk with every slot held: a buy simply waits (not a halt)", risk(validate(dict(asdict(beta), slots=1)), full, [Order("B", "BUY", "STP", 1.0, 1, "turn")], {}) == [])
    rest = [{"coid": "p_ACME_20260924_reentry", "ticker": "ACME", "side": "BUY", "type": "STP", "level": 52.15, "qty": 640, "why": "re-entry",
             "children": [{"side": "SELL", "type": "TRAIL", "level": None, "pct": 0.0094, "why": "trail", "qty": 640}, {"side": "SELL", "type": "STP", "level": 47.82, "pct": None, "why": "swing-end", "qty": 640}]}]
    view = {"orders": [{"coid": "p_ACME_20260924_reentry_c0_trail", "ticker": "ACME", "side": "SELL", "status": "PreSubmitted", "filled": 0, "avg": None}, {"coid": "p_ACME_20260924_reentry", "ticker": "ACME", "side": "BUY", "status": "Filled", "filled": 640, "avg": 52.52}],
            "fills": [], "positions": {"ACME": {"qty": 640, "avg": 52.52}}}
    v = broker_verdict(rest, {}, view)
    chk("broker verdict with the executions feed empty (the first real read): the parent filled per its order row (640 @ 52.52), the trail child resting, the swing-end child MISSING; the position explained by the row's filled quantity",
        [(l["state"], l["ibkr"][:13]) for l in v["orders"]] == [("filled", "filled 640 @ "), ("resting", "PreSubmitted"), ("missing", "MISSING at IB")] and "52.5200" in v["orders"][0]["ibkr"] and v["positions"][0]["state"] == "filled" and v["ok"] is False, str(v))
    view["fills"] = [{"coid": "p_ACME_20260924_reentry", "ticker": "ACME", "side": "BUY", "price": 52.52, "qty": 640, "at": "20260925-13:30:01"}]
    v = broker_verdict(rest, {}, view)
    chk("with the execution listed too: the time joins the line and the quantity is not counted twice", v["orders"][0]["ibkr"].endswith("at 20260925-13:30:01") and v["positions"][0]["state"] == "filled", str(v["orders"][0]))
    v = broker_verdict(rest, {}, {"orders": [], "fills": view["fills"], "positions": {"ACME": {"qty": 640, "avg": 52.52}}})
    chk("an execution whose order is no longer listed still explains the position and fills its line", v["orders"][0]["state"] == "filled" and v["positions"][0]["state"] == "filled")
    exits = [{"coid": "p_ACME_20260925_trail", "ticker": "ACME", "side": "SELL", "type": "TRAIL", "level": 52.24, "pct": 0.0094, "qty": 640, "why": "trail", "children": []},
             {"coid": "p_ACME_20260925_turnexit", "ticker": "ACME", "side": "SELL", "type": "STP", "level": 47.9, "pct": None, "qty": 640, "why": "turn-exit", "children": []}]
    vs = broker_verdict(exits, {}, {"orders": [{"coid": "p_ACME_20260925_trail", "ticker": "ACME", "side": "SELL", "status": "Filled", "filled": 640, "avg": 50.11}, {"coid": "p_ACME_20260925_turnexit", "ticker": "ACME", "side": "SELL", "status": "Cancelled", "filled": 0, "avg": None}], "fills": [], "positions": {}})
    chk("a position's two exits, one filled and the other cancelled by IBKR (the pair): the cancelled one is SPENT, said so with its pair's name, and the book is fine", [l["state"] for l in vs["orders"]] == ["filled", "spent"] and vs["orders"][1]["ibkr"] == "cancelled by IBKR - its pair filled (trail)" and vs["ok"], str(vs["orders"]))
    vs2 = broker_verdict(exits, {}, {"orders": [{"coid": "p_ACME_20260925_trail", "ticker": "ACME", "side": "SELL", "status": "Filled", "filled": 640, "avg": 50.11}], "fills": [], "positions": {}})
    chk("the cancelled pair no longer listed at all: gone, its pair filled - spent, fine", vs2["orders"][1]["state"] == "spent" and vs2["orders"][1]["ibkr"].startswith("gone - its pair filled") and vs2["ok"], str(vs2["orders"][1]))
    vs3 = broker_verdict(exits, {}, {"orders": [{"coid": "p_ACME_20260925_trail", "ticker": "ACME", "side": "SELL", "status": "Cancelled", "filled": 0, "avg": None}], "fills": [], "positions": {}})
    chk("an exit cancelled with no filled pair and nothing held: the cancelled one stays OTHER (unexplained, the book not fine); the unlisted one with nothing held to sell is spent", vs3["orders"][0]["state"] == "other" and vs3["orders"][1]["state"] == "spent" and not vs3["ok"], str(vs3["orders"]))
    vs4 = broker_verdict(rest, {}, {"orders": [{"coid": "p_ACME_20260924_reentry", "ticker": "ACME", "side": "BUY", "status": "Cancelled", "filled": 0, "avg": None}], "fills": [], "positions": {}})
    chk("a cancelled BUY is never spent: other, the book not fine", vs4["orders"][0]["state"] == "other" and not vs4["ok"], str(vs4["orders"][0]))
    v2 = broker_verdict([], {"ACME": 640}, {"orders": [], "fills": [], "positions": {"ACME": {"qty": 640, "avg": 52.67}}})
    chk("a held position at the broker as the book has it is fine", v2["positions"][0]["state"] == "held" and v2["ok"])
    v3 = broker_verdict([], {"ACME": 640}, {"orders": [], "fills": [], "positions": {}})
    chk("a position the book holds that the broker does not is MISSING", v3["positions"][0]["state"] == "missing" and not v3["ok"])
    v4 = broker_verdict([], {}, {"orders": [], "fills": [], "positions": {"XYZ": {"qty": 10, "avg": 1.0}}})
    chk("a position at the broker that nothing explains is UNKNOWN", v4["positions"][0]["state"] == "unknown" and not v4["ok"])
    view["positions"] = {"ACME": {"qty": 640, "avg": 52.5267, "mark": 53.47, "unrealized": 603.7}}
    v5 = broker_verdict(rest, {}, view, cash=100000.0)
    chk("the book's equity now = cash - bought today (640 x 52.52 per the order row) + positions at IBKR's mark (640 x 53.47) = 100,608.00, before fees",
        abs(v5["equity_now"] - (100000.0 - 640 * 52.52 + 640 * 53.47)) < 0.01, v5["equity_now"])
    rec = [{"t": "2026-09-25", "kind": "fill", "ticker": "ACME", "side": "BUY", "qty": 100, "price": 52.42}, {"t": "2026-09-25", "kind": "fill", "ticker": "ACME", "side": "BUY", "qty": 540, "price": 52.54}]
    view["orders"][1]["avg"] = 52.52125                          # the order row's average of the two pieces
    v5b = broker_verdict(rest, {"ACME": 640}, view, cash=100000.0 - 33613.6, recorded=rec)
    chk("once the ledger holds today's pieces (cash 66386.4), equity now nets nothing twice: 66386.4 + 640 x 53.47 = 100,607.20",
        abs(v5b["equity_now"] - (66386.4 + 640 * 53.47)) < 0.05, v5b["equity_now"])
    v5c = broker_verdict(rest, {"ACME": 640}, view, cash=100000.0 - 33613.6 + 200 * 55.0, recorded=rec + [{"t": "2026-09-25", "kind": "fill", "ticker": "ACME", "side": "SELL", "qty": 200, "price": 55.0}])
    chk("a sell the ledger already holds is not added twice either", abs(v5c["equity_now"] - (100000.0 - 33613.6 + 200 * 55.0 + 640 * 53.47)) < 0.05, v5c["equity_now"])
    v6 = broker_verdict([], {"ACME": 640}, {"orders": [], "fills": [], "positions": {"ACME": {"qty": 640, "avg": 52.5267, "mark": None}}}, cash=66386.4)
    chk("no mark at IBKR = no equity now (never a guess)", v6["equity_now"] is None and v6["positions"][0]["state"] == "held")
    chk("without the ledger's cash there is no equity now", "equity_now" in v4 and v4["equity_now"] is None)
    bc = validate({"name": "c", "rule": SAVED_RULE + "turn", "res": "1D", "list": {"names": ["ACME"]}, "slots": 1, "capital": 100000, "costs": {"per_share": 0.005, "min": 1.0, "slip": 0.0}})
    chk("a book may carry its cost model", bc.costs == {"per_share": 0.005, "min": 1.0, "slip": 0.0})
    try:
        validate({"name": "c", "rule": SAVED_RULE + "turn", "res": "1D", "list": {"names": ["ACME"]}, "slots": 1, "capital": 100000, "costs": {"per_share": 0.005, "fee": 1}}); chk("a cost model with an unknown key is refused", False)
    except ValueError:
        chk("a cost model with an unknown key is refused", True)
    bm = validate(dict(asdict(beta), repick="monthly"))
    chk("monthly: the first close of a new calendar month re-picks, the same month does not", is_pick_date(bm, "2026-10-01", "2026-09-25") and not is_pick_date(bm, "2026-09-30", "2026-09-25") and is_pick_date(bm, "2027-01-04", "2026-12-31"))
    stA = BookState(name="x", cash=50000.0, positions={"A": Position("A", 100, 200.0, "d")}, capital=70000.0)
    stC = BookState(name="x", cash=1000.0, positions={"A": Position("A", 100, 50.0, "t")})
    chk("an exit beside a resize sale covers what surely remains: a stop for 60 with a resize sale of 40 on 100 held passes", len(risk(beta, stC, [Order("A", "SELL", "MOO", None, 40, "resize"), Order("A", "SELL", "STP", 47.0, 60, "turn-exit")], {"A": 50.0})) == 2)
    try:
        risk(beta, stC, [Order("A", "SELL", "MOO", None, 40, "resize"), Order("A", "SELL", "STP", 47.0, 100, "turn-exit")], {"A": 50.0}); chk("a stop for the whole 100 beside a resize sale of 40 is a halt (both could fill at the open: short 40)", False)
    except Halt as ex:
        chk("a stop for the whole 100 beside a resize sale of 40 is a halt (both could fill at the open: short 40)", "less a resize sale of 40" in str(ex), str(ex))
    rz = risk(beta, stA, [Order("A", "BUY", "MOO", None, 50, "resize"), Order("A", "SELL", "MOO", None, 40, "resize")], {"A": 250.0})
    chk("risk lets a resize buy add to a held name and a resize sell take part of it", len(rz) == 2)
    # THE MIRROR (2026-09-29)
    bp_ = validate({"name": "px", "rule": SAVED_RULE + "turn", "res": "1D", "list": {"names": ["ACME"]}, "slots": 1, "capital": 100000, "mode": "ibkr-paper"})
    mm = mirror_of(bp_)
    chk("a paper book's mirror: <name>.mirror, mode sim, the same rule / list / slots / capital / repick, IBKR's fixed pricing as its costs when the book names none",
        mm and mm.name == "px.mirror" and mm.mode == "sim" and (mm.rule, mm.list, mm.slots, mm.capital, mm.repick) == (bp_.rule, bp_.list, bp_.slots, bp_.capital, bp_.repick) and mm.costs == MIRROR_COSTS and is_mirror(mm) and not is_mirror(bp_))
    bc_ = validate({"name": "pc", "rule": SAVED_RULE + "turn", "res": "1D", "list": {"names": ["ACME"]}, "slots": 1, "capital": 100000, "mode": "ibkr-paper", "costs": {"per_share": 0.01, "min": 2.0, "slip": 0.02}})
    chk("a book that names costs hands them to its mirror; a sim book has no mirror; with_mirrors puts each mirror right after its book",
        mirror_of(bc_).costs == {"per_share": 0.01, "min": 2.0, "slip": 0.02} and mirror_of(validate({"name": "s1", "rule": SAVED_RULE + "turn", "res": "1D", "list": {"names": ["ACME"]}, "slots": 1, "capital": 1000})) is None
        and [b.name for b in with_mirrors([bp_, validate({"name": "s1", "rule": SAVED_RULE + "turn", "res": "1D", "list": {"names": ["ACME"]}, "slots": 1, "capital": 1000}), bc_])] == ["px", "px.mirror", "s1", "pc", "pc.mirror"])
    # THE ROWS IBKR GETS (2026-09-29)
    odF = {"coid": "p_DYNA_20260928_reentry", "ticker": "DYNA", "side": "BUY", "type": "STP", "level": 179.98, "qty": 4, "why": "re-entry", "children": [{"type": "TRAIL", "pct": 0.0158, "floor": None, "why": "trail"}, {"type": "STP", "level": 156.88, "why": "swing-end"}]}
    rwf = ibkr_rows(odF, fill=206.32); rwl = ibkr_rows(odF)
    chk("the entry day's trail: pct under the FILL once known (DYNA bought 206.32 on a gap over its 179.98 level: the stop at 203.06, the study's), under the level until then (177.14); the swing's exit unmoved",
        [r["level"] for r in rwf] == [179.98, 203.06, 156.88] and [r["level"] for r in rwl] == [179.98, 177.14, 156.88], str(([r["level"] for r in rwf], [r["level"] for r in rwl])))
    rws = ibkr_rows({"coid": "p_ACME_20260925_trail", "ticker": "ACME", "side": "SELL", "type": "TRAIL", "level": 52.2355, "pct": 0.0094, "qty": 640, "why": "trail", "children": []})
    chk("a trail goes to IBKR as a STOP at the level the reader set at the close (2 dp), GTC - never a trailing order", rws == [{"coid": "p_ACME_20260925_trail", "side": "SELL", "type": "STP", "level": 52.24, "qty": 640, "tif": "GTC", "parent": None, "why": "trail"}], str(rws))
    rws = ibkr_rows(rest[0])
    chk("a buy stop with its children: the parent, the trail child at the parent's level less its distance (51.66), the swing-end at its level - stops by parentId",
        [(r["coid"], r["side"], r["type"], r["level"], r["parent"]) for r in rws] == [("p_ACME_20260924_reentry", "BUY", "STP", 52.15, None), ("p_ACME_20260924_reentry_c0_trail", "SELL", "STP", 51.66, "p_ACME_20260924_reentry"), ("p_ACME_20260924_reentry_c1_swingend", "SELL", "STP", 47.82, "p_ACME_20260924_reentry")], str(rws))
    rws = ibkr_rows({"coid": "p_T_20260928_follow", "ticker": "T", "side": "BUY", "type": "MOO", "level": None, "qty": 10, "why": "follow", "children": [{"side": "SELL", "type": "STP", "level": 98.5, "pct": None, "floor": None, "why": "trail", "qty": 10}]})
    chk("a market-on-open follow buy is MKT OPG with its exits attached as stops at their levels", [(r["type"], r["tif"], r["level"], r["parent"]) for r in rws] == [("MKT", "OPG", None, None), ("STP", "GTC", 98.5, "p_T_20260928_follow")], str(rws))
    vj = broker_verdict(rest, {}, {"orders": [{"coid": "p_ACME_20260924_reentry", "ticker": "ACME", "side": "BUY", "status": "Filled", "filled": 640, "avg": 52.52}], "fills": [], "positions": {"ACME": {"qty": 640, "avg": 52.52}}}, judged={"p_ACME_20260924_reentry"})
    chk("an entry judged (filled at its level, not the open): its children are OFF for the day, said so, and the book is fine without them at IBKR", [l["state"] for l in vj["orders"]] == ["filled", "judged", "judged"] and vj["ok"] and "the close judges" in vj["orders"][1]["ibkr"], str([(l["state"], l["ibkr"][:30]) for l in vj["orders"]]))
    # THE MIRROR HOLDS WHAT IBKR HOLDS (2026-10-02): matcher_order's children, born at a fill, sit where ibkr_rows sends IBKR's for that fill
    import matcher as _M, exchange_time as _XT
    shapes = [{"ticker": "T", "side": "BUY", "type": "STP", "level": 100.0, "qty": 10, "why": "break", "coid": "c1",
               "children": [{"side": "SELL", "type": "TRAIL", "pct": 0.02, "floor": None, "why": "trail"}, {"side": "SELL", "type": "STP", "level": 95.0, "why": "turn-exit"}]},
              {"ticker": "T", "side": "BUY", "type": "STP", "level": 100.0, "qty": 10, "why": "break", "coid": "c2",
               "children": [{"side": "SELL", "type": "TRAIL", "pct": 0.10, "floor": 93.0, "why": "trail"}, {"side": "SELL", "type": "STP", "pct": 0.05, "floor": 94.0, "why": "stop"}]},
              {"ticker": "T", "side": "BUY", "type": "MOO", "level": None, "qty": 10, "why": "turn", "coid": "c3",
               "children": [{"side": "SELL", "type": "TRAIL", "pct": 0.02, "floor": None, "why": "trail"}]}]
    cal_m = _calendar(); dm = "2026-09-28"; agree = True; notes_m = []
    for od in shapes:
        mo = matcher_order(od)
        bk = _M.Book(); _M.place(bk, mo, _XT.et("2026-09-25", "16:00"), cal_m)
        day = {"o": 101.5, "h": 102.0, "l": 101.0, "c": 101.8}          # opens through the 100 stop (filled at 101.5) / the market-on-open's print
        src_m = _TL.TapeSource({"T": [(_XT.size_named(1, "day"), [dict(day, date=dm)])]})
        bk2, _a = _M.advance(bk, "T", _XT.et("2026-09-25", "16:00"), cal_m.close(dm), _M.Sessions(src_m, cal_m))
        fill = bk2.fills[0]["price"]
        born = sorted(round(o.level, 2) for o in bk2.orders if o.parent is not None)
        sent = sorted(r["level"] for r in ibkr_rows(od, fill=fill) if r["parent"] is not None)
        agree = agree and born == sent
        notes_m.append((od["coid"], fill, born, sent))
    chk("the mirror holds what IBKR holds: for each shape, the children the matcher births at the fill sit where ibkr_rows sends IBKR's (a trail under the fill, above its floor; a stop at its level or its floor; a market-on-open's trail child under its fill too - 2026-10-03; was: a market-on-open's trail child sent to neither)",
        agree and notes_m[2][2] == [99.47] and notes_m[0][2] == [95.0, 99.47], str(notes_m))
    moo = dict(shapes[2], mark=100.0)
    before = [(r["type"], r["level"], r["parent"]) for r in ibkr_rows(moo)]
    after = [(r["type"], r["level"], r["parent"]) for r in ibkr_rows(moo, fill=101.5)]
    try:
        ibkr_rows(dict(shapes[2], mark=None)); unmarked = None
    except ValueError as ex:
        unmarked = str(ex)
    chk("a next-open buy's trail goes to IBKR with it: under the close it was decided at (100 x 0.98 = 98.00) until the fill, then under the fill (101.5 x 0.98 = 99.47); without that close it is refused, never guessed",
        before == [("MKT", None, None), ("STP", 98.0, "c3")] and after == [("MKT", None, None), ("STP", 99.47, "c3")] and unmarked and "mark" in unmarked, str((before, after, unmarked)))
    # THE BOOKS' NEW LOCATION FILLED: a book of a spec is written naming the saved strategy it is given, the rest of it as it stood; one not
    # given is refused in words and nothing is written; a second run writes the same
    import scratch
    old_f, new_f = scratch.folder(prefix="books-old-"), os.path.join(scratch.folder(prefix="books-new-"), "books_2")
    wk_old = {"name": "weekly", "rule": "smacross50:200~xnext_open/next_open", "res": "1W", "list": {"names": ["T@2018-01-02"]}, "slots": 1, "capital": 100000, "mode": "ibkr-paper", "repick": "never"}
    for nm_, d_ in (("weekly", wk_old), ("other", dict(wk_old, name="other"))):
        with open(os.path.join(old_f, nm_ + ".json"), "w", encoding="utf-8") as f_:
            json.dump(d_, f_)
    try:
        fill_books(old_f, new_f, {"weekly": "turn weekly"})
        said_f = None
    except ValueError as e:
        said_f = str(e)
    written_none = not os.path.exists(new_f)
    got_f = fill_books(old_f, new_f, {"weekly": "turn weekly", "other": "turn weekly"})
    again_f = fill_books(old_f, new_f, {"weekly": "turn weekly", "other": "turn weekly"})
    back = load(new_f)
    chk("THE BOOKS' NEW LOCATION FILLED: a book of a spec not given its saved strategy is refused in words and nothing is written; given, each is written naming it, the rest as it stood, and loads; a second run the same",
        said_f is not None and "'other'" in said_f and written_none and got_f == again_f == ["other.json", "weekly.json"]
        and [(b_.name, b_.rule, b_.res, b_.list, b_.mode) for b_ in back] == [("other", "saved:turn weekly", "1W", wk_old["list"], "ibkr-paper"), ("weekly", "saved:turn weekly", "1W", wk_old["list"], "ibkr-paper")], (said_f, written_none, got_f))
    return ok


if __name__ == "__main__":
    import sys
    if sys.argv[1:2] == ["--fill"]:                           # python books.py --fill <book>=<saved strategy> ...: the old folder into paths.BOOKS (fill_books)
        import paths
        print(fill_books(str(paths.BOOKS.parent / "books"), str(paths.BOOKS), dict(a.split("=", 1) for a in sys.argv[2:])))
        sys.exit(0)
    sys.exit(0 if _selftest() else 1)
