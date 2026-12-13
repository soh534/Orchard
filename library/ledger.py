# -*- coding: utf-8 -*-
"""THE LEDGER (the Books foundation, 2026-09-24): one append-only JSON-lines file per book, the only thing that crosses a process
line. Every record carries the exchange date it belongs to and a kind:

  orders  {"t", "kind": "orders", "from": the close it was computed at, "at": the moment it went to the broker (YYYYMMDD-HH:MM:SS
          exchange time - a cycle's now, a command's now, a backfill's close; since 2026-10-02), "orders": [...]}   written BEFORE the day exists
  fill    {"t", "kind": "fill", "ticker", "side", "price", "qty", "why", "coid", "fee", "at"}    what the broker reported
  fee     {"t", "kind": "fee", "exec", "coid", "ticker", "side", "qty", "price", "fee"}     a fill's commission learned after the fill was recorded (once per execution)
  capital {"t", "kind": "capital", "capital"}                                                the allocation set from the pane: the difference enters or leaves the cash; held names resize at the next open
  pick    {"t", "kind": "pick", "names": [...]}                                            the list in force from this close
  cmd     {"t", "kind": "cmd", "cmd": pause | resume | remove}                              a command the trader acted on
  halt    {"t", "kind": "halt", "reason"}                                                   the risk stage's refusal / the ladder's end
  undecided {"t", "kind": "undecided", "why", "unknown": [{"name", "size", "known", "asked"}]}    the close of t could not be decided: its
          next open passed first - why (said from what was known when it was written: the book halted, what the decision read not known,
          an error, no round reaching it), and when what it read was not known, each name, the size read, the moment its data was known
          through, the moment asked; written before that close's done - nothing was sent; no effect on the state
  done    {"t", "kind": "done"}                                                             the end mark of a closed day (its orders, or its undecided)

WHERE A BOOK STANDS (THE BOOK'S ROUND): a day is CLOSED by one of two records only - its decision (an orders record: the close it was
decided from) or its undecided record; `done` ends the same fact. The replay's `closed` is the newest closed day - never read from a
clock nor from any other record's date; the book stands at the trading day after it (trader.stands: the calendar's step). THE DATE
RULE IS FOR FACTS: a record that is a fact of a day (FACTS: the session something happened in, or the close it was computed at or
closes) is never dated before the newest fact; a LABEL (LABELS: a command, a capital move, a halt, the reconcile's notes) carries the
day the book stood at when it was written, is not compared, and nothing reads its date. A kind of neither is refused.

replay(records) rebuilds the BookState from the lines alone; the snapshot is a convenience rebuilt from the ledger and CHECKED
against it on every start - anything that cannot be rebuilt from the ledger does not exist. Appends are flushed and fsynced;
the snapshot is written atomically (fileio: tmp + replace, the one way)."""
import json
import os
from pathlib import Path

import fileio
from books import BookState, Position
import env  # noqa: E402,F401                        # where this process stands: where its starter named it, else a session's own (env.stand_as)

FACTS = frozenset(("fill", "fee", "orders", "pick", "done", "undecided", "reset", "interest", "order_end", "resend", "resend_failed", "slip", "entryday"))   # a fact of a day: the session it happened in, or the close it was computed at or closes
LABELS = frozenset(("cmd", "capital", "halt", "sync", "differ", "agree"))   # the day the book stood at when written: not compared, read by nothing

# WHAT A BOOK TAKES IS ITS STATE'S FACT (2026-12-11): each state command - the statuses a book takes it in, the status it leads to. The one
# word: replay reads where a command leads from here, the server serves what a book takes from here, the page draws it, the door refuses
# what is not taken. A halted book is resumed from the pane: resume is taken when halted. The reason (a halt's) stands until the book runs.
STATE_COMMANDS = {"pause": (("running",), "paused"),
                  "resume": (("paused", "halted"), "running"),
                  "remove": (("running", "paused", "halted"), "removed")}
COMMANDS = tuple(STATE_COMMANDS) + ("capital",)                      # every command a book's queue carries: the state commands and the capital command (its effect the capital record's)
STATUSES = tuple(dict.fromkeys(s for taken, to in STATE_COMMANDS.values() for s in taken + (to,)))   # running, paused, halted, removed - every status the word names (halted: a halt record's)


def takes(status):
    """The state commands a book in `status` takes, in the word's order; a removed book takes none. A status the word does not name is refused."""
    if status not in STATUSES:
        raise ValueError("a book's status is one of %s, not %r" % (", ".join(STATUSES), status))
    return [c for c, (taken, _to) in STATE_COMMANDS.items() if status in taken]


def heading(status, pending):
    """WHERE THE QUEUE LEADS (2026-12-12, A COMMAND IS ANSWERED WHERE IT IS PRESSED): the status a book in `status` stands at once the trader has
    taken the untaken lines `pending` (pending_commands' lines) - folded over the one word as the replay folds a recorded command, whatever the
    status it meets; capital moves nothing; with none waiting it is the status itself. A status the word does not name is refused, as takes
    refuses it; a command the queue does not carry is refused, as the replay refuses it."""
    if status not in STATUSES:
        raise ValueError("a book's status is one of %s, not %r" % (", ".join(STATUSES), status))
    for c in pending:
        cmd = c.get("cmd")
        if cmd not in COMMANDS:
            raise ValueError("a book's queue carries %s, not %r" % (", ".join(COMMANDS), cmd))
        if cmd in STATE_COMMANDS:
            status = STATE_COMMANDS[cmd][1]
    return status


class Unreplayable(ValueError):
    """THE LEDGER CANNOT BE REPLAYED: a line that is not a record, a record the replay cannot apply, a snapshot the records no longer replay
    to - the ledger's own fact, named where the replay meets it, so whoever catches it knows what failed (the trader's trouble kind)."""


def state_dir(root, name):
    d = Path(root) / name
    d.mkdir(parents=True, exist_ok=True)
    return d


def append(root, name, rec):
    """Append one record to the book's ledger, durably: the line is flushed and fsynced before this returns. A record needs a
    date and a kind of FACTS or LABELS; a fact's date must not go back before the newest fact's - a label's is not compared."""
    if "t" not in rec or "kind" not in rec:
        raise ValueError("a ledger record carries t and kind: %r" % rec)
    if rec["kind"] not in FACTS and rec["kind"] not in LABELS:
        raise ValueError("ledger %s: record kind %r is neither a fact of a day nor a label" % (name, rec["kind"]))
    d = state_dir(root, name); p = d / "ledger.jsonl"
    if rec["kind"] in FACTS:
        last = None
        for r in read(root, name):
            if r["kind"] in FACTS:
                last = r["t"] if last is None or r["t"] > last else last
        if last is not None and rec["t"] < last:
            raise ValueError("ledger %s: a %s for %s after the fact of %s" % (name, rec["kind"], rec["t"], last))
    line = json.dumps(rec, separators=(",", ":"), sort_keys=True)
    with open(p, "a", encoding="utf-8") as f:
        f.write(line + "\n"); f.flush(); os.fsync(f.fileno())


def read(root, name):
    p = Path(root) / name / "ledger.jsonl"
    if not p.exists():
        return []
    out = []
    for i, ln in enumerate(fileio.read_text(p).splitlines()):        # whole: the account layer's repair replaces a book's ledger
        ln = ln.strip()
        if ln:
            try:
                out.append(json.loads(ln))
            except ValueError as ex:
                raise Unreplayable("ledger %s: line %d is not a record (%s)" % (name, i + 1, ex)) from ex
    return out


def version(root, names):
    """THE LEDGERS' VERSION (2026-11-28, A BOOK'S BROKER WORD IS KEYED BY THE LEDGERS IT IS JUDGED BESIDE): a digest of the ledger bytes of the
    named books, in name order - each name, then its ledger's bytes (a book without a ledger gives its name and nothing). Equal ledgers give
    an equal version; an append to any of them, or the account layer's repair replacing one, gives another. A pure read through the file layer."""
    import hashlib
    h = hashlib.sha256()
    for name in sorted(names):
        p = Path(root) / name / "ledger.jsonl"
        body = fileio.read_bytes(p) if p.exists() else b""
        h.update(("%s\0%d\0" % (name, len(body))).encode("utf-8"))
        h.update(body)
    return h.hexdigest()


def opening_ends(records):
    """WHAT BECAME OF THE OPENING ORDERS IBKR ENDED UNFILLED, in the newest session any ended (2026-11-04, THE PAPER BOOK AT A LATE OPEN) - the pane's words, from the ledger alone: one
    row per order, oldest first: t, at, ticker, side, qty, status, reason (IBKR's), and when it was sent again sent (its client id), sent_at, failed (why the sending failed: its state is
    not known), price (the mean of its fills so far), open and slip (against the official open, % - positive is worse)."""
    ends = [r for r in records if r["kind"] == "order_end"]
    if not ends:
        return []
    newest = max(r["t"] for r in ends)
    sent = {r["of"]: r for r in records if r["kind"] == "resend"}
    failed = {r["of"]: r for r in records if r["kind"] == "resend_failed"}
    slips = {r["coid"]: r for r in records if r["kind"] == "slip"}
    out = []
    for r in ends:
        if r["t"] != newest:
            continue
        row = {k: r.get(k) for k in ("t", "at", "ticker", "side", "qty", "status", "reason")}
        rs = sent.get(r["coid"])
        if rs is not None:
            coid = rs["order"]["coid"]
            fills = [f for f in records if f["kind"] == "fill" and f.get("coid") == coid]
            done = sum(int(f["qty"]) for f in fills)
            sl = slips.get(coid)
            row.update({"sent": coid, "sent_at": rs.get("at"), "failed": (failed.get(r["coid"]) or {}).get("reason"), "price": sum(int(f["qty"]) * float(f["price"]) for f in fills) / done if done else None,
                        "open": sl["open"] if sl else None, "slip": sl["slip"] if sl else None})
        out.append(row)
    return out


def last_orders(records):
    """THE BOOK'S INTENT (one lookup for the trader, the reconcile and the pane, 2026-10-03): its last orders record, or None."""
    last = next((r for r in reversed(records) if r["kind"] == "orders"), None)
    sent = {r["of"]: r["order"] for r in records if r["kind"] == "resend"} if last is not None else None   # an order sent again in another's place stands as what was sent (THE PAPER BOOK AT A LATE OPEN)
    return dict(last, orders=[sent.get(od.get("coid"), od) for od in last.get("orders", [])]) if sent else last


def judged(records):
    """The client ids of the entries judged for the day (an entryday record not at the open): their children are off at the broker."""
    return {r["coid"] for r in records if r["kind"] == "entryday" and not r.get("at_open")}


def equity_curve(name, capital, records, mark):
    """A BOOK'S EQUITY BY COMPLETED DATE (2026-10-03, from the Books pane, where an entry price stood in for a missing close): at each
    done record the ledger's own replay to it (a short, a fee learned later, a capital move), every position marked by mark(ticker,
    date) - the last close on or before that date (dataset_query.close_asof). A position with no price at all leaves that date's
    equity unknown (None), never a guess. [[date, equity | None]]."""
    out = []
    for k, r in enumerate(records):
        if r["kind"] == "done":
            st = replay(name, capital, records[:k + 1])
            vals = {p.ticker: mark(p.ticker, r["t"]) for p in st.positions.values()}
            unknown = any(v is None for v in vals.values())
            out.append([r["t"], None if unknown else round(st.cash + sum(p.qty * vals[p.ticker] for p in st.positions.values()), 2)])
    return out


def max_drawdown(curve):
    """The deepest fall from a peak along an equity curve, in percent; an unknown date is passed over."""
    peak = dd = 0.0
    for _t, e in curve:
        if e is None:
            continue
        peak = max(peak, e)
        dd = max(dd, 1 - e / peak) if peak else dd
    return round(100 * dd, 2)


def queue_command(root, name, cmd):
    """THE ONE WRITER OF A BOOK'S COMMAND QUEUE (2026-10-03): one line appended to commands.jsonl beside the ledger, flushed to the
    disk - the pane's commands go through here and nothing else writes the file; pending_commands reads it."""
    d = Path(root) / name
    d.mkdir(parents=True, exist_ok=True)
    with open(d / "commands.jsonl", "a", encoding="utf-8") as f:
        f.write(json.dumps(cmd) + "\n"); f.flush(); os.fsync(f.fileno())


def pending_commands(root, name, records):
    """THE QUEUE'S UNTAKEN LINES (2026-09-29, one reader for the trader and the pane): the lines of commands.jsonl beside the ledger
    not yet acted on - matched by count, the ledger's cmd records being the ones taken (the file is append-only, the app writes it,
    the trader reads it; the count is the cursor)."""
    p = Path(root) / name / "commands.jsonl"
    if not p.exists():
        return []
    lines = [json.loads(x) for x in p.read_text(encoding="utf-8").splitlines() if x.strip()]
    acted = sum(1 for r in records if r["kind"] == "cmd")
    return lines[acted:]


def replay(name, capital, records):
    """The BookState from the ledger alone: fills move cash and positions, picks set the list, commands and halts set the status,
    done marks the last completed date. AN ORDER FILLS IN PIECES (2026-09-25: IBKR filled one buy stop as 100 + 557): every execution
    is its own fill record; a BUY piece of the order that opened a position (the same client id) adds to it - quantity summed, the
    entry the volume-weighted price; a SELL piece takes from the position and closes it at zero. A fill that contradicts the state
    (a buy of a held long under another order, a side that is neither) is a corrupt ledger and raises - it is never smoothed over.
    A SELL BEYOND WHAT IS HELD OPENS A SHORT (2026-09-28, the SPHB over-sell: the broker filled the trader's own trail after a stale
    child had already sold the position): a fact the broker reported under this book's client ids, held here as a negative
    position; a long-only book cannot keep it - books.risk halts on it - but the ledger never refuses what happened."""
    st = BookState(name=name, cash=float(capital), capital=float(capital))
    for r in records:
        k = r["kind"]
        if k == "fill":
            tk, q, px, coid = r["ticker"], int(r["qty"]), float(r["price"]), str(r.get("coid") or "")
            sleeve = str(r.get("sleeve") or "")
            key = lot_key(tk, sleeve)                                # A MIX BOOK'S LOT IS ITS SLEEVE'S (2026-10-25): two sleeves may hold one ticker, each its own lot; a book of one strategy keys by the ticker as before
            if sleeve:
                sl = st.sleeves.setdefault(sleeve, {"cash": 0.0, "base": 0.0})
                sl["cash"] -= float(r.get("fee") or 0.0)
                sl["cash"] += (q * px if r["side"] == "SELL" else -q * px)   # the sleeve's own cash moves with its fills; the book's below
            st.cash -= float(r.get("fee") or 0.0)                   # THE FEE (2026-09-26): the broker's commission on this execution leaves the cash - equity is net of fees; a record without one (the sim's, the old ones) costs nothing
            held = st.positions.get(key)
            if r["side"] == "BUY":
                if held is not None and held.qty > 0 and (not coid or held.coid != coid) and r.get("why") not in ("resize", "flatten"):   # a resize buy adds to a held position under its own id (the capital command)
                    raise Unreplayable("ledger %s: a buy of %s while held (%s)" % (name, tk, r["t"]))
                if held is None:
                    st.positions[key] = Position(tk, q, px, r["t"], r.get("why", "turn"), coid, sleeve)
                elif held.qty > 0:
                    held.entry = (held.qty * held.entry + q * px) / (held.qty + q); held.qty += q
                elif q <= -held.qty:                                   # covering a short (the account layer's flatten): the short shrinks, its entry stays
                    held.qty += q
                else:                                                  # covered and beyond: what remains is a long opened at this fill
                    held.qty += q; held.entry = px; held.t = r["t"]; held.why = r.get("why", "turn"); held.coid = coid
                st.cash -= q * px
            elif r["side"] == "SELL":
                if held is None:                                       # nothing held: a short opens - the broker did it under this book's ids
                    st.positions[key] = Position(tk, -q, px, r["t"], r.get("why", "turn"), coid, sleeve)
                elif held.qty < 0:                                     # more short, at the volume-weighted price
                    held.entry = (-held.qty * held.entry + q * px) / (-held.qty + q); held.qty -= q
                elif held.qty >= q:
                    held.qty -= q
                else:                                                  # the long closed and a short opened with the excess, at this fill
                    held.qty -= q; held.entry = px; held.t = r["t"]; held.why = r.get("why", "turn"); held.coid = coid
                st.cash += q * px
            else:
                raise Unreplayable("ledger %s: a fill with side %r" % (name, r["side"]))
            if key in st.positions and st.positions[key].qty == 0:
                del st.positions[key]
        elif k == "pick":
            st.names = list(r["names"]); st.picked_on = r["t"]
        elif k == "cmd":
            if r["cmd"] in STATE_COMMANDS:                            # a recorded command is applied whatever the status was: the ledger holds what was taken
                st.status = STATE_COMMANDS[r["cmd"]][1]
                if st.status == "running":
                    st.reason = ""
            elif r["cmd"] == "capital":
                pass                                              # acted on: the capital record that follows carries the effect
            else:
                raise Unreplayable("ledger %s: command %r" % (name, r["cmd"]))
        elif k == "halt":
            st.status = "halted"; st.reason = r.get("reason", "")
        elif k == "capital":                                          # THE ALLOCATION MOVES (2026-09-28, the capital command): the difference enters or leaves the cash
            new = float(r["capital"])
            st.cash += new - st.capital; st.capital = new
        elif k == "reset":                                            # A MIX BOOK'S RESET (2026-10-25): at the first session of a new candle of the mix's reset size the sleeves are handed their allocations of the equity - each sleeve's cash and base as the trader computed them from the marks then (the facts; the arithmetic is library/mixbook.py's)
            for sleeve, v in r["sleeves"].items():
                st.sleeves[sleeve] = {"cash": float(v["cash"]), "base": float(v["base"])}
        elif k == "interest":                                         # THE SIM MIRROR'S BORROWING COST (2026-10-25): the mix's rate on the net debit over the night, taken from the book's cash (the mix's rule: the base pays, every sleeve's money untouched until the next reset)
            st.cash -= float(r["amount"])
        elif k == "fee":                                              # A FACT LEARNED LATER (2026-09-26): the commission of a fill recorded before fees were read - appended once per execution, taken from cash
            st.cash -= float(r.get("fee") or 0.0)
        elif k == "done":
            st.last_t = r["t"]
        elif k == "orders":
            st.decided = r["from"] if st.decided is None or r["from"] > st.decided else st.decided   # THE DECIDED CLOSE (2026-10-03): written before the broker is asked, so a close decided and then halted counts
            st.closed = r["from"] if st.closed is None or r["from"] > st.closed else st.closed      # a decision closes the day it was decided from
        elif k == "entryday":
            pass                                              # THE ENTRY DAY'S READING (2026-09-29): a buy filled at the open (its stop live that day) or at its level (the close judges) - a fact about orders, no effect on the state
        elif k in ("differ", "agree"):
            pass                                              # THE RECONCILE'S VIEW OF THE POSITIONS (2026-10-03): a first disagreement, and their agreeing again - facts the next round reads, no effect on the state
        elif k in ("order_end", "resend", "resend_failed", "slip"):      # what became of an opening order, IBKR's word and the trader's deed (2026-11-04): only a fill moves the money
            pass
        elif k == "undecided":
            st.closed = r["t"] if st.closed is None or r["t"] > st.closed else st.closed            # A DAY THAT COULD NOT BE DECIDED before its next open: closed, nothing sent ('done' follows)
        elif k == "sync":
            pass                                              # THE RECONCILE'S DEEDS (2026-09-29): what was cancelled or re-placed at the broker to match the intent - a fact about orders, no effect on the state
        else:
            raise Unreplayable("ledger %s: record kind %r" % (name, k))
    return st


def sleeves_by_coid(records):
    """A MIX BOOK'S SLEEVE PER CLIENT ID (2026-10-25): every orders record names the sleeve of each order it placed; a fill echoes the
    id, so the fill's sleeve is read here - from the ledger's own words, never parsed out of the id."""
    out = {}
    for r in records:
        for od in r.get("orders", []) if r["kind"] == "orders" else [r["order"]] if r["kind"] == "resend" else []:
            if od.get("coid") and od.get("sleeve"):
                out[od["coid"]] = od["sleeve"]
    return out


def lot_key(ticker, sleeve=""):
    """The key a position is kept under: the ticker for a book of one strategy; the sleeve's own lot of the ticker in a mix book."""
    return ticker if not sleeve else "%s/%s" % (sleeve, ticker)


def schema():
    """THE STATE'S SHAPE (2026-09-28): the BookState fields in order. A snapshot carries the shape it was written under, so one from
    older code is known to be OLDER, not wrong - the sim SPHB book's Friday snapshot, without the capital field added on Sunday, was
    refused as a disagreement every round for twenty hours."""
    from dataclasses import fields
    return "v3:" + "|".join(f.name for f in fields(BookState))   # v3 (2026-10-25): the sleeves   # v2 (2026-09-29): the snapshot also carries the count of records it was replayed from


def snapshot(root, name, st, n=None):
    """Write the state atomically beside the ledger, under the shape it has now, with the count of records it stands on (the
    ledger's length now, unless given) - the one way (fileio, 2026-11-09: the factstore's replace this imported had gone, so a bare
    os.replace stood in and was refused while the supervisor's page read the file)."""
    from dataclasses import asdict
    if n is None:
        n = len(read(root, name))
    fileio.write_json(state_dir(root, name) / "state.json", {"schema": schema(), "n": int(n), "state": asdict(st)}, indent=1, sort_keys=True)


def read_snapshot(root, name):
    """The snapshot's state as written, whatever its shape (the supervisor's page reads it); None without one."""
    p = Path(root) / name / "state.json"
    if not p.exists():
        return None
    snap = fileio.read_json(p)
    return snap.get("state") if isinstance(snap, dict) and "schema" in snap else snap


def load_state(root, name, capital, log=None):
    """The state on start: the ledger replayed, CHECKED against the snapshot if one exists. A snapshot of the same shape that
    disagrees is raised with the fields named, never resolved silently; a snapshot of another shape (older code wrote it) is a
    stale cache: rebuilt from the ledger, and said through `log`."""
    from dataclasses import asdict
    recs = read(root, name)
    st = replay(name, capital, recs)
    p = Path(root) / name / "state.json"
    if p.exists():
        snap = fileio.read_json(p)
        if not (isinstance(snap, dict) and snap.get("schema") == schema()):
            if log:
                log("book %s: the snapshot's shape (%s) is not the code's (%s) - rebuilt from the ledger" % (name, (snap.get("schema") if isinstance(snap, dict) else None) or "no schema", schema()))
            snapshot(root, name, st, len(recs))
        else:
            n = int(snap.get("n", len(recs)))
            if n > len(recs):
                raise Unreplayable("book %s: the ledger holds %d records, the snapshot was replayed from %d - records are missing - stop and look" % (name, len(recs), n))
            seen = asdict(replay(name, capital, recs[:n]))
            a, b = {k: v for k, v in snap["state"].items() if k != "name"}, {k: v for k, v in seen.items() if k != "name"}   # THE NAME IS THE FOLDER'S, NOT THE LEDGER'S (2026-09-29): a renamed folder's snapshot names the old book; the records replay the same
            if a != b:                                             # the records the snapshot stood on no longer replay to it: the ledger was changed under it
                diff = sorted(k for k in set(a) | set(b) if a.get(k) != b.get(k))
                raise Unreplayable("book %s: the snapshot disagrees with the ledger's replay of its %d records on %s (snapshot %s, replay %s) - stop and look"
                                 % (name, n, diff, {k: a.get(k) for k in diff}, {k: b.get(k) for k in diff}))
            if n < len(recs):                                      # the ledger grew after the snapshot (2026-09-29: fills appended while the replay was refusing them): a cache behind, not a disagreement
                if log:
                    log("book %s: the snapshot stood on %d of %d records - rebuilt from the ledger" % (name, n, len(recs)))
                snapshot(root, name, st, len(recs))
            elif snap["state"].get("name") != name:                 # the folder was renamed under its snapshot: the cache takes the folder's name
                if log:
                    log("book %s: the snapshot was written under the name %r - rewritten under the folder's" % (name, snap["state"].get("name")))
                snapshot(root, name, st, len(recs))
    else:
        snapshot(root, name, st, len(recs))                        # no snapshot (a fresh book; a repair removed it): the cache is written now - the page lists books by it (2026-09-29)
    return st


def _selftest():
    import tempfile
    ok = True
    def chk(nm, cond, note=""):
        nonlocal ok
        ok = ok and bool(cond)
        print(("PASS " if cond else "FAIL "), nm, note)
    root = tempfile.mkdtemp(prefix="orchard-ledger-")
    recs = [{"t": "2026-09-24", "kind": "pick", "names": ["SPHB"]},
            {"t": "2026-09-24", "kind": "orders", "from": "2026-09-24", "orders": [{"ticker": "SPHB", "side": "BUY", "type": "STP", "level": 153.2, "qty": 650, "why": "turn"}]},
            {"t": "2026-09-25", "kind": "fill", "ticker": "SPHB", "side": "BUY", "price": 153.2, "qty": 650, "why": "turn", "coid": "a"},
            {"t": "2026-09-25", "kind": "done"},
            {"t": "2026-09-26", "kind": "fill", "ticker": "SPHB", "side": "SELL", "price": 155.0, "qty": 650, "why": "trail", "coid": "b"},
            {"t": "2026-09-26", "kind": "cmd", "cmd": "pause"},
            {"t": "2026-09-26", "kind": "done"}]
    for r in recs:
        append(root, "sphb", r)
    st = replay("sphb", 100000, read(root, "sphb"))
    chk("replay: the pick sets the list, the buy takes cash and opens the position, the sell returns it and closes, the command pauses, done marks the date",
        st.names == ["SPHB"] and st.positions == {} and abs(st.cash - (100000 - 650 * 153.2 + 650 * 155.0)) < 1e-6 and st.status == "paused" and st.last_t == "2026-09-26" and st.picked_on == "2026-09-24", str(st))
    st2 = replay("sphb", 100000, read(root, "sphb"))
    chk("replay is deterministic", st == st2)
    (Path(root) / "sphb" / "state.json").unlink(missing_ok=True)
    got0 = load_state(root, "sphb", 100000)
    chk("no snapshot yet: load_state writes it from the ledger", got0 == st and (Path(root) / "sphb" / "state.json").exists())
    snapshot(root, "sphb", st)
    chk("the snapshot equals its replay and load_state accepts it", load_state(root, "sphb", 100000) == st)
    p = Path(root) / "sphb" / "state.json"
    s_ = json.load(open(p, encoding="utf-8")); s_["state"]["cash"] += 1; json.dump(s_, open(p, "w", encoding="utf-8"))
    try:
        load_state(root, "sphb", 100000); chk("a snapshot of the same shape that disagrees with the ledger is refused, naming the field", False)
    except ValueError as ex:
        chk("a snapshot of the same shape that disagrees with the ledger is refused, naming the field", "['cash']" in str(ex) and "snapshot" in str(ex), str(ex))
    from dataclasses import asdict
    json.dump(dict(asdict(st), cash=st.cash + 1), open(p, "w", encoding="utf-8"))          # a snapshot as older code wrote it: no shape, and the numbers of an older state
    said = []
    got = load_state(root, "sphb", 100000, log=said.append)
    chk("a snapshot of another shape is a stale cache: rebuilt from the ledger and said, and the file now carries the code's shape",
        got == st and len(said) == 1 and "rebuilt" in said[0] and json.load(open(p, encoding="utf-8")).get("schema") == schema() and read_snapshot(root, "sphb") == asdict(st), str(said))
    json.dump({"schema": "name|cash", "state": {"name": "sphb", "cash": 1.0}}, open(p, "w", encoding="utf-8"))
    got = load_state(root, "sphb", 100000)
    chk("a snapshot under another shape's name is rebuilt too, whatever its numbers", got == st and json.load(open(p, encoding="utf-8")).get("schema") == schema())
    n_now = len(read(root, "sphb"))
    append(root, "sphb", {"t": "2026-09-27", "kind": "fill", "ticker": "SPHB", "side": "BUY", "price": 150.0, "qty": 10, "why": "turn", "coid": "z"})
    said2 = []
    got2 = load_state(root, "sphb", 100000, log=said2.append)
    snap2 = json.load(open(p, encoding="utf-8"))
    chk("a ledger that grew after the snapshot is a cache behind, not a disagreement: rebuilt, said, and the snapshot now stands on every record",
        got2.positions["SPHB"].qty == 10 and len(said2) == 1 and "stood on %d of %d" % (n_now, n_now + 1) in said2[0] and snap2["n"] == n_now + 1 and snap2["state"]["positions"]["SPHB"]["qty"] == 10, str(said2))
    s3 = json.load(open(p, encoding="utf-8")); s3["state"]["cash"] += 1; json.dump(s3, open(p, "w", encoding="utf-8"))
    append(root, "sphb", {"t": "2026-09-28", "kind": "done"})
    try:
        load_state(root, "sphb", 100000); chk("a snapshot whose own records replay to something else is refused even when the ledger grew since", False)
    except ValueError as ex:
        chk("a snapshot whose own records replay to something else is refused even when the ledger grew since", "['cash']" in str(ex), str(ex))
    snapshot(root, "sphb", replay("sphb", 100000, read(root, "sphb")))
    s4 = json.load(open(p, encoding="utf-8")); s4["n"] = 999; json.dump(s4, open(p, "w", encoding="utf-8"))
    try:
        load_state(root, "sphb", 100000); chk("a snapshot that stood on more records than the ledger holds means records are missing: refused", False)
    except ValueError as ex:
        chk("a snapshot that stood on more records than the ledger holds means records are missing: refused", "missing" in str(ex))
    try:
        append(root, "sphb", {"t": "2026-09-20", "kind": "done"}); chk("a record dated before the last is refused", False)
    except ValueError:
        chk("a record dated before the last is refused", True)
    # THE DATE RULE IS FOR FACTS (R10): every fact kind dated before the newest fact is refused; every label of any date is taken, and
    # a label dated after the newest fact moves no fact's floor; a kind of neither is refused
    rootR = tempfile.mkdtemp(prefix="orchard-ledger-")
    append(rootR, "r", {"t": "2026-09-24", "kind": "orders", "from": "2026-09-24", "at": "20260924-16:00:00", "orders": []})
    append(rootR, "r", {"t": "2026-09-24", "kind": "done"})
    refusedR = {}
    for k in sorted(FACTS):
        try:
            append(rootR, "r", {"t": "2026-09-23", "kind": k}); refusedR[k] = False
        except ValueError:
            refusedR[k] = True
    body = {"cmd": {"cmd": "resume"}, "capital": {"capital": 100.0}, "halt": {"reason": "x"}, "differ": {"positions": {}}}
    for k in sorted(LABELS):
        for t_ in ("2026-09-01", "2026-12-31"):
            append(rootR, "r", dict({"t": t_, "kind": k}, **body.get(k, {})))
    append(rootR, "r", {"t": "2026-09-25", "kind": "fill", "ticker": "X", "side": "BUY", "price": 1.0, "qty": 1, "why": "turn", "coid": "c"})
    try:
        append(rootR, "r", {"t": "2026-09-25", "kind": "nope"}); odd = False
    except ValueError:
        odd = True
    recR = read(rootR, "r")
    chk("THE DATE RULE IS FOR FACTS: each of the %d fact kinds dated before the newest fact is refused; each of the %d label kinds is taken dated before and after it, and a fill of the session after the last close is taken after a label dated weeks later; a kind of neither is refused"
        % (len(FACTS), len(LABELS)), all(refusedR.values()) and len(recR) == 2 + 2 * len(LABELS) + 1 and recR[-1]["kind"] == "fill" and odd and not (FACTS & LABELS), str(refusedR))
    stR = replay("r", 100, recR + [{"t": "2026-09-25", "kind": "undecided", "why": "x"}, {"t": "2026-09-25", "kind": "done"}])
    chk("the last closed day is the replay's: the newest orders 'from' or undecided day, whatever the labels' dates", replay("r", 100, recR).closed == "2026-09-24" and stR.closed == "2026-09-25", (replay("r", 100, recR).closed, stR.closed))
    st_sh = replay("x", 1000, [{"t": "d", "kind": "fill", "ticker": "A", "side": "SELL", "price": 10.0, "qty": 3, "why": "trail", "coid": "x_A_d_trail"}])
    chk("a sell of what is not held opens a SHORT - the fact the broker reported, never refused: -3 at the fill, the cash up", st_sh.positions["A"].qty == -3 and st_sh.positions["A"].entry == 10.0 and abs(st_sh.cash - 1030.0) < 1e-9)
    st_kl = replay("x", 1000, [{"t": "d", "kind": "fill", "ticker": "A", "side": "SELL", "price": 10.0, "qty": 3, "why": "trail", "coid": "x_A_d_trail"},
                                {"t": "d", "kind": "fill", "ticker": "A", "side": "BUY", "price": 9.0, "qty": 3, "why": "turn", "coid": "x_A_d_turn"}])
    chk("a buy covers the short exactly: flat, the cash the round trip", "A" not in st_kl.positions and abs(st_kl.cash - (1000 + 30 - 27)) < 1e-9)
    st_ov = replay("x", 1000, [{"t": "d", "kind": "fill", "ticker": "A", "side": "SELL", "price": 10.0, "qty": 3, "why": "trail", "coid": "x_A_d_trail"},
                                {"t": "d", "kind": "fill", "ticker": "A", "side": "SELL", "price": 12.0, "qty": 1, "why": "trail", "coid": "x_A_d_trail"},
                                {"t": "d", "kind": "fill", "ticker": "A", "side": "BUY", "price": 9.0, "qty": 1, "why": "flatten", "coid": "x_A_d_flatten"},
                                {"t": "e", "kind": "fill", "ticker": "A", "side": "BUY", "price": 8.0, "qty": 5, "why": "flatten", "coid": "x_A_e_flatten"}])
    chk("a short grows at the volume-weighted price (-4 @ 10.5), a partial cover shrinks it (-3, entry kept), a cover beyond it leaves a long of the excess at that fill (+2 @ 8)",
        st_ov.positions["A"].qty == 2 and st_ov.positions["A"].entry == 8.0 and st_ov.positions["A"].t == "e" and abs(st_ov.cash - (1000 + 30 + 12 - 9 - 40)) < 1e-9, str(st_ov.positions))
    pieces = [{"t": "2026-09-25", "kind": "fill", "ticker": "SPHB", "side": "BUY", "price": 152.42, "qty": 100, "why": "reentry", "coid": "p_SPHB_20260924a6_reentry"},
              {"t": "2026-09-25", "kind": "fill", "ticker": "SPHB", "side": "BUY", "price": 152.54, "qty": 557, "why": "reentry", "coid": "p_SPHB_20260924a6_reentry"}]
    st = replay("x", 100000, pieces)
    st_fee = replay("x", 100000, [dict(pieces[0], fee=1.0), dict(pieces[1], fee=2.285)])
    st_cap = replay("x", 100000, pieces + [{"t": "2026-09-26", "kind": "capital", "capital": 130000.0},
                                          {"t": "2026-09-29", "kind": "fill", "ticker": "SPHB", "side": "BUY", "price": 153.0, "qty": 100, "why": "resize", "coid": "p_SPHB_20260926_resize"}])
    chk("a capital record moves the allocation and the cash by the difference; a resize buy adds to the held position under its own id",
        st_cap.capital == 130000.0 and abs(st_cap.cash - (100000 - 100 * 152.42 - 557 * 152.54 + 30000 - 100 * 153.0)) < 1e-6 and st_cap.positions["SPHB"].qty == 757, (st_cap.capital, st_cap.cash))
    st_late = replay("x", 100000, pieces + [{"t": "2026-09-25", "kind": "fee", "exec": "x1", "coid": pieces[0]["coid"], "ticker": "SPHB", "qty": 100, "price": 152.42, "fee": 1.0}])
    chk("a fee record learned later leaves the cash like the fill's own fee would have", abs(st_late.cash - (100000 - 100 * 152.42 - 557 * 152.54 - 1.0)) < 1e-6)
    chk("the fee on a fill leaves the cash: 100 + 557 shares with $1.00 + $2.285 of commission -> cash down by the shares AND $3.285",
        abs(st_fee.cash - (100000 - 100 * 152.42 - 557 * 152.54 - 3.285)) < 1e-6 and st_fee.positions["SPHB"].qty == 657, st_fee.cash)
    chk("an order filled in two pieces (the desktop's 100 + 557) is one position of 657 at the volume-weighted entry, the cash down by both",
        st.positions["SPHB"].qty == 657 and abs(st.positions["SPHB"].entry - (100 * 152.42 + 557 * 152.54) / 657) < 1e-9 and abs(st.cash - (100000 - 100 * 152.42 - 557 * 152.54)) < 1e-6 and st.positions["SPHB"].coid == "p_SPHB_20260924a6_reentry")
    try:
        replay("x", 100000, pieces + [{"t": "2026-09-26", "kind": "fill", "ticker": "SPHB", "side": "BUY", "price": 150.0, "qty": 10, "why": "turn", "coid": "p_SPHB_20260925_turn"}])
        chk("a buy of a held name under ANOTHER order is still a corrupt ledger", False)
    except ValueError:
        chk("a buy of a held name under ANOTHER order is still a corrupt ledger", True)
    st = replay("x", 100000, pieces + [{"t": "2026-09-26", "kind": "fill", "ticker": "SPHB", "side": "SELL", "price": 155.0, "qty": 200, "why": "trail", "coid": "p_SPHB_20260924a6_reentry_c0_trail"},
                                      {"t": "2026-09-26", "kind": "fill", "ticker": "SPHB", "side": "SELL", "price": 155.1, "qty": 457, "why": "trail", "coid": "p_SPHB_20260924a6_reentry_c0_trail"}])
    chk("an exit filled in two pieces takes the position to zero and closes it", "SPHB" not in st.positions and abs(st.cash - (100000 - 100 * 152.42 - 557 * 152.54 + 200 * 155.0 + 457 * 155.1)) < 1e-6)
    st_x = replay("x", 100000, pieces + [{"t": "2026-09-26", "kind": "fill", "ticker": "SPHB", "side": "SELL", "price": 155.0, "qty": 700, "why": "trail", "coid": "c"}])
    chk("a sell of more than held (the SPHB over-sell): the long closes and a short of the excess opens at that fill - the fact, held", st_x.positions["SPHB"].qty == -43 and st_x.positions["SPHB"].entry == 155.0 and st_x.positions["SPHB"].coid == "c")
    try:
        append(root, "sphb", {"kind": "done"}); chk("a record without a date is refused", False)
    except ValueError:
        chk("a record without a date is refused", True)
    # THE NAME IS THE FOLDER'S (2026-09-29): a renamed folder loads
    import shutil as _sh
    rootN = tempfile.mkdtemp(prefix="orchard-ledger-")
    append(rootN, "old", {"t": "2026-09-25", "kind": "pick", "names": ["SPHB"]}); append(rootN, "old", {"t": "2026-09-25", "kind": "done"})
    load_state(rootN, "old", 1000.0)
    _sh.move(str(Path(rootN) / "old"), str(Path(rootN) / "new.mirror"))
    saidN = []
    stN = load_state(rootN, "new.mirror", 1000.0, log=saidN.append)
    snapN = read_snapshot(rootN, "new.mirror")
    chk("a folder renamed under its snapshot loads: the state replays, the snapshot is rewritten under the folder's name, said once", stN.name == "new.mirror" and stN.names == ["SPHB"] and snapN and snapN.get("name") == "new.mirror" and len(saidN) == 1 and "rewritten" in saidN[0], str(saidN))
    chk("loaded again: quiet", load_state(rootN, "new.mirror", 1000.0, log=saidN.append).name == "new.mirror" and len(saidN) == 1)
    append(rootN, "new.mirror", {"t": "2026-09-26", "kind": "fill", "ticker": "SPHB", "side": "BUY", "price": 10.0, "qty": 1, "why": "turn", "coid": "x"})
    (Path(rootN) / "new.mirror" / "state.json").write_text((Path(rootN) / "new.mirror" / "state.json").read_text(encoding="utf-8").replace('"cash": 1000.0', '"cash": 999.0'), encoding="utf-8")
    try:
        load_state(rootN, "new.mirror", 1000.0); refusedN = False
    except ValueError as ex:
        refusedN = "cash" in str(ex)
    chk("a snapshot whose records replay to something else is still refused (the cash named), the name aside", refusedN)
    # THE QUEUE'S UNTAKEN LINES (2026-09-29): the count is the cursor
    rootQ = tempfile.mkdtemp(prefix="orchard-ledger-")
    chk("no queue file: nothing pending", pending_commands(rootQ, "q", []) == [])
    (Path(rootQ) / "q").mkdir(parents=True, exist_ok=True)
    (Path(rootQ) / "q" / "commands.jsonl").write_text('{"cmd": "pause"}\n{"cmd": "capital", "value": 30000}\n\n{"cmd": "resume"}\n', encoding="utf-8")
    chk("three lines, none taken: all three pending, blank lines skipped", [c["cmd"] for c in pending_commands(rootQ, "q", [])] == ["pause", "capital", "resume"])
    chk("two cmd records in the ledger: the third line alone is pending", [c["cmd"] for c in pending_commands(rootQ, "q", [{"kind": "cmd"}, {"kind": "fill"}, {"kind": "cmd"}])] == ["resume"])
    # WHAT A BOOK TAKES IS ITS STATE'S FACT (2026-12-11): the owner's word written out here by hand - for every status, the state commands it
    # takes; each taken command replayed from that status leads where the word says; a halted book takes resume, never pause; removed takes none
    word = {"running": ["pause", "remove"], "paused": ["resume", "remove"], "halted": ["resume", "remove"], "removed": []}
    leads = {"pause": "paused", "resume": "running", "remove": "removed"}
    into = {"running": [], "paused": [{"t": "d", "kind": "cmd", "cmd": "pause"}], "halted": [{"t": "d", "kind": "halt", "reason": "the rig's halt"}], "removed": [{"t": "d", "kind": "cmd", "cmd": "remove"}]}
    stood = {s: replay("k", 100, into[s]).status for s in word}
    taken_ok = {s: takes(s) == word[s] for s in word}
    led = {(s, c): replay("k", 100, into[s] + [{"t": "d", "kind": "cmd", "cmd": c}]).status for s in word for c in word[s]}
    try:
        takes("unreplayable"); odd_status = False
    except ValueError:
        odd_status = True
    chk("WHAT A BOOK TAKES IS ITS STATE'S FACT: for each of the %d statuses the state commands it takes are the word's, in its order; every taken command replayed from that status leads where the word says; a status the word does not name is refused"
        % len(word), all(stood[s] == s for s in word) and all(taken_ok.values()) and all(led[(s, c)] == leads[c] for (s, c) in led) and len(led) == 6 and set(STATUSES) == set(word) and set(STATE_COMMANDS) == set(leads) and odd_status,
        (stood, taken_ok, led))
    chk("a HALTED book takes resume and not pause; a removed book takes none; every command a queue carries is a state command or capital",
        "resume" in takes("halted") and "pause" not in takes("halted") and takes("removed") == [] and COMMANDS == ("pause", "resume", "remove", "capital"), (takes("halted"), takes("removed"), COMMANDS))
    seq = [{"t": "d", "kind": "cmd", "cmd": "pause"}, {"t": "d", "kind": "cmd", "cmd": "resume"}, {"t": "d", "kind": "cmd", "cmd": "resume"}, {"t": "d", "kind": "halt", "reason": "r"},
           {"t": "d", "kind": "cmd", "cmd": "pause"}, {"t": "d", "kind": "cmd", "cmd": "remove"}, {"t": "d", "kind": "cmd", "cmd": "resume"}, {"t": "d", "kind": "cmd", "cmd": "capital"}]
    walked = [(lambda s_: (s_.status, s_.reason))(replay("k", 100, seq[:i + 1])) for i in range(len(seq))]
    try:
        replay("k", 100, seq + [{"t": "d", "kind": "cmd", "cmd": "explode"}]); odd_cmd = False
    except ValueError:
        odd_cmd = True
    chk("a recorded command is applied whatever the status was, as every existing ledger was replayed: two resumes in a row run, a halt's reason stands through pause and remove until the book runs again, capital leaves the status; an unknown command raises",
        walked == [("paused", ""), ("running", ""), ("running", ""), ("halted", "r"), ("paused", "r"), ("removed", "r"), ("running", ""), ("running", "")] and odd_cmd, walked)
    # WHERE THE QUEUE LEADS (2026-12-12): the status after the untaken lines, by the same word; what a book takes is asked of where it heads
    q_ = lambda *cs: [{"cmd": c, "at": "2026-12-12 02:26:%02d" % i} for i, c in enumerate(cs)]
    still = {s: heading(s, []) for s in STATUSES}
    h1, h2, h3 = heading("halted", q_("resume")), heading("halted", q_("resume", "pause")), heading("halted", q_("resume", "pause", "remove"))
    h_cap = (heading("halted", q_("capital")), heading("paused", q_("resume", "capital")))
    try:
        heading("unreplayable", []); odd_head = False
    except ValueError:
        odd_head = True
    try:
        heading("running", q_("explode")); odd_line = False
    except ValueError:
        odd_line = True
    chk("WHERE THE QUEUE LEADS: with nothing waiting a book heads where it stands (all %d statuses); halted + resume waiting heads to running and takes pause and remove, not resume; "
        "resume then pause -> paused (takes resume and remove); then remove -> removed (takes none); capital moves nothing; an unknown status and an unknown line are refused" % len(STATUSES),
        all(still[s] == s for s in STATUSES) and h1 == "running" and takes(h1) == ["pause", "remove"] and h2 == "paused" and takes(h2) == ["resume", "remove"]
        and h3 == "removed" and takes(h3) == [] and h_cap == ("halted", "running") and odd_head and odd_line, (still, h1, h2, h3, h_cap, odd_head, odd_line))
    # A BOOK'S EQUITY BY COMPLETED DATE (2026-10-03): the replay at each done record, marked at the last close on or before it; no price = unknown
    recE = [{"t": "2026-09-01", "kind": "fill", "ticker": "X", "side": "BUY", "price": 10.0, "qty": 100, "why": "turn", "coid": "e_X_1"}, {"t": "2026-09-01", "kind": "done"},
            {"t": "2026-09-02", "kind": "done"}, {"t": "2026-09-03", "kind": "fill", "ticker": "Y", "side": "BUY", "price": 20.0, "qty": 10, "why": "turn", "coid": "e_Y_1"},
            {"t": "2026-09-03", "kind": "done"}, {"t": "2026-09-04", "kind": "fill", "ticker": "Y", "side": "SELL", "price": 22.0, "qty": 10, "why": "trail", "coid": "e_Y_1_c0_trail"},
            {"t": "2026-09-04", "kind": "done"}]
    px = {("X", "2026-09-01"): 11.0, ("X", "2026-09-02"): 9.0, ("X", "2026-09-03"): 12.0, ("X", "2026-09-04"): 12.0}
    curveE = equity_curve("e", 2000.0, recE, lambda tk, t: px.get((tk, t)))
    chk("the equity by completed date: the replay at each done record, every position at its close - and a held name with no price makes that date unknown (Y on 09-03), never its entry standing in",
        curveE == [["2026-09-01", 2100.0], ["2026-09-02", 1900.0], ["2026-09-03", None], ["2026-09-04", 2220.0]], curveE)
    chk("the deepest drawdown passes an unknown date over: 2100 -> 1900 = 9.52 %", max_drawdown(curveE) == 9.52, max_drawdown(curveE))
    recJ = [{"kind": "orders", "t": "a", "orders": [1]}, {"kind": "entryday", "coid": "x", "at_open": True}, {"kind": "entryday", "coid": "y"}, {"kind": "orders", "t": "b", "orders": [2]}, {"kind": "fill"}]
    chk("the intent is the last orders record; the judged entries are those not filled at the open", last_orders(recJ)["t"] == "b" and last_orders([]) is None and judged(recJ) == {"y"})
    import threading
    held = Path(root) / "sphb" / "state.json"
    opened, release = threading.Event(), threading.Event()

    def hold():
        with open(held, "rb"):
            opened.set()
            release.wait(5)
    th = threading.Thread(target=hold)
    th.start()
    opened.wait(5)
    threading.Timer(0.5, release.set).start()
    try:
        snapshot(root, "sphb", st)
        wrote = "written"
    except Exception as ex:
        wrote = "%s: %s" % (type(ex).__name__, ex)
    release.set()
    th.join()
    chk("THE SNAPSHOT WRITTEN WHILE A READER HOLDS IT (2026-11-09, the supervisor's page reads it): the write waits out the read and lands, never refused", wrote == "written" and read_snapshot(root, "sphb") == asdict(st), wrote)
    # THE LEDGERS' VERSION (2026-11-28): equal for equal ledgers, whatever the folder and the order the names are given in; another after an
    # append to any named book; other names, another version; a book without a ledger counts by its name
    rootW, rootW2 = tempfile.mkdtemp(prefix="orchard-ledger-"), tempfile.mkdtemp(prefix="orchard-ledger-")
    for rw in (rootW, rootW2):
        append(rw, "w", {"t": "2026-09-24", "kind": "pick", "names": ["SPHB"]})
        append(rw, "m", {"t": "2026-09-24", "kind": "pick", "names": ["QQQ"]})
    v_same, v_other = version(rootW, ["w", "m"]), version(rootW2, ["m", "w"])
    v_none = version(rootW, ["w", "m", "absent"])
    append(rootW, "m", {"t": "2026-09-24", "kind": "done"})
    v_mate = version(rootW, ["w", "m"])
    append(rootW, "w", {"t": "2026-09-24", "kind": "done"})
    v_own = version(rootW, ["w", "m"])
    append(rootW, "x", {"t": "2026-09-24", "kind": "done"})
    v_unnamed = version(rootW, ["w", "m"])
    chk("THE LEDGERS' VERSION: equal for equal ledgers in two folders, the names in either order; an append to either named book gives another each time; "
        "another name (one without a ledger) gives another; an unnamed book does not count",
        v_same == v_other and len({v_same, v_mate, v_own, v_none}) == 4 and version(rootW, ["w"]) != version(rootW, ["m"]) and v_unnamed == v_own,
        (v_same[:8], v_other[:8], v_none[:8], v_mate[:8], v_own[:8]))
    print("RESULT:", "ALL PASS" if ok else "FAILURES")
    return ok


if __name__ == "__main__":
    import sys
    sys.exit(0 if _selftest() else 1)
