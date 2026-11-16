# -*- coding: utf-8 -*-
"""THE ACCOUNT LAYER (2026-09-28, after the SPHB over-sell): what ONE brokerage account is, independent of the books that sit on it -
its positions, its live orders, its executions as the broker reports them - and the administrative operations on it, each recorded
in the account's own ledger (.local/state/account/ledger.jsonl) and each confirmed by reading the broker back, never by the send:

  flatten(ticker)          close the account's NET position in a name at market, under a client id no book claims
                           (account_TICKER_date_flatten); the execution enters the account ledger when the broker lists it
  repair_order(book, day)  a book's fill records of one exchange day rewritten in the order the broker's own execution list
                           gives (its time stamp), each record gaining that time - the broker's clock, not a hand edit; the
                           old file kept beside it, the book's snapshot removed so it is rebuilt from the ledger

Commands reach this layer through .local/state/account/commands.jsonl (the server's /account/cmd writes a line; the pane or a
person asks); the trader executes the new ones at the start of every round and records each as a cmd record, so a command is
acted on once (matched by count, as the books' commands are). Nothing here decides anything about a strategy: it is the hand
that puts the account where a person said it must be, and writes down what it did.
"""
import fileio
import json
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import exchange_time as XT
import ledger as L
from books import Order
import env  # noqa: E402,F401                        # where this process stands: where its starter named it, else a session's own (env.stand_as)

BOOK = "account"                                                  # the client-id prefix of the account's own orders: no book claims them


def root_of(books_root):
    """The account's directory beside the books' (.local/state/account)."""
    return Path(books_root).parent / "account"


def read(root):
    p = Path(root) / "ledger.jsonl"
    if not p.exists():
        return []
    return [json.loads(x) for x in p.read_text(encoding="utf-8").splitlines() if x.strip()]


def append(root, rec):
    d = Path(root); d.mkdir(parents=True, exist_ok=True)
    p = d / "ledger.jsonl"
    with open(p, "a", encoding="utf-8") as f:
        f.write(json.dumps(rec, sort_keys=True) + "\n"); f.flush(); os.fsync(f.fileno())


class Waiting(Exception):
    """A book that cannot act this round for a reason that is not its own (an account-mate's ledger cannot be replayed, so the account's
    positions cannot be attributed): said each round, never a halt - there is nothing to resume."""


def others_holdings(books_, root, book):
    """What the OTHER IBKR books on the same account hold, {ticker: qty}, from their ledgers - the account's position less this is the
    book's. A mate whose ledger cannot be replayed raises Waiting: this book waits, said, until the mate is whole (2026-09-29)."""
    out = {}
    for b in books_:
        if b.name == book.name or b.mode != book.mode or b.mode not in ("ibkr-paper", "ibkr-live"):
            continue
        try:
            st = L.replay(b.name, b.capital, L.read(root, b.name))
        except Exception as ex:
            raise Waiting("%s: its ledger cannot be replayed (%s: %s) - the account's positions cannot be attributed" % (b.name, type(ex).__name__, str(ex)[:160]))
        for p in st.positions.values():                           # by ticker: a mix book's lots of one name summed (2026-10-25)
            out[p.ticker] = out.get(p.ticker, 0) + p.qty
    return out


def queue_command(root, cmd):
    """THE ONE WRITER OF THE ACCOUNT'S COMMAND QUEUE (2026-10-03): one line appended to its commands.jsonl, flushed to the disk - the
    pane's flatten / repair / assign and the trader's flatten of a short go through here; new_commands reads it."""
    d = Path(root)
    d.mkdir(parents=True, exist_ok=True)
    with open(d / "commands.jsonl", "a", encoding="utf-8") as f:
        f.write(json.dumps(cmd) + "\n"); f.flush(); os.fsync(f.fileno())


def new_commands(root):
    """The command lines not yet acted on (the ledger's cmd records are the ones acted on, matched by count)."""
    p = Path(root) / "commands.jsonl"
    if not p.exists():
        return []
    lines = [json.loads(x) for x in p.read_text(encoding="utf-8").splitlines() if x.strip()]
    acted = sum(1 for r in read(root) if r["kind"] == "cmd")
    return lines[acted:]


def now_s():
    return time.strftime("%Y-%m-%d %H:%M:%S")


def flatten(broker, root, ticker, t, log=print, wait=60, held=None):
    """Close a position in `ticker` at market. For a BOOK (close the book's positions and restart the same
    book): `broker` is the book's adapter, `held` the book's ledger position, and the order goes under the book's own client id
    (book_TICKER_date_flatten) - the fill enters the BOOK's ledger through its own settle, like any other fill, and the book resumes
    flat with its history whole. For the account itself (a position no book's ledger holds): the account's adapter, the net
    position from the broker, the client id under `account`, and the fill recorded here. Returns the record written."""
    who = broker.book or BOOK
    qty = held if held is not None else broker.positions().get(ticker, (0, 0.0))[0]
    if not qty:
        rec = {"t": t, "at": now_s(), "kind": "flatten", "book": who, "ticker": ticker, "qty": 0, "note": "flat already"}
        append(root, rec); log("[account %s] flatten %s %s: flat already" % (t, who, ticker))
        return rec
    n = sum(1 for r in read(root) if r["kind"] == "flatten" and r.get("ticker") == ticker and r.get("book") == who and r["t"] == t and r.get("qty"))
    coid = "%s_%s_%s%s_flatten" % (who, ticker, t.replace("-", ""), "" if n == 0 else "a%d" % (n + 1))   # one client id per submission
    side = "BUY" if qty < 0 else "SELL"
    broker.place(t, [Order(ticker=ticker, side=side, type="MKT", level=None, qty=abs(qty), why="flatten", coid=coid)], XT.stamp(XT.now()))
    rec = {"t": t, "at": now_s(), "kind": "flatten", "book": who, "ticker": ticker, "side": side, "qty": abs(qty), "was": qty, "coid": coid}
    append(root, rec); log("[account %s] flatten %s %s: it holds %d - %s %d at market (%s)" % (t, who, ticker, qty, side, abs(qty), coid))
    if who != BOOK:
        return rec                                                    # the book's own settle records the fill in the book's ledger
    t0 = time.time(); done = 0
    while time.time() - t0 < wait:
        done += settle(broker, root, t, log)
        if done >= abs(qty):
            break
        time.sleep(2.0)
    if done < abs(qty):
        log("[account %s] flatten %s: %d of %d filled within %d s - the rest is recorded as it is listed" % (t, ticker, done, abs(qty), wait))
    return rec


def settle(broker, root, t, log=print):
    """The account's own executions the broker lists and this ledger does not yet hold, appended; returns the shares filled."""
    n = 0
    for f in broker.settle(t):
        append(root, {"t": f.t, "at": f.at, "kind": "fill", "ticker": f.ticker, "side": f.side, "price": f.price, "qty": f.qty, "why": f.why, "coid": f.coid, "fee": f.fee})
        log("[account %s] fill %s %d %s @ %.4f (%s)" % (f.t, f.side, f.qty, f.ticker, f.price, f.why)); n += f.qty
    return n


def repair_order(broker, books_root, root, book, day, log=print):
    """A book's fill records of `day` in the broker's execution-time order. Every record must match one execution the broker
    lists for that day (client id, side, quantity, price); otherwise nothing is written and the reason is raised. The fills keep
    their slots among the day's other records; the old file stays beside the new; the snapshot goes (rebuilt from the ledger)."""
    recs = L.read(books_root, book)
    slots = [i for i, r in enumerate(recs) if r["kind"] == "fill" and r["t"] == day]
    if not slots:
        raise ValueError("repair-order: %s has no fill records on %s" % (book, day))
    exs = [e for e in broker.executions(10) if e["t"] == day]
    used = set(); timed = []
    for i in slots:
        r = recs[i]
        hit = next((e for e in exs if e["id"] not in used and e["coid"] == r.get("coid") and e["side"] == r["side"] and e["qty"] == int(r["qty"]) and abs(e["price"] - float(r["price"])) < 1e-6), None)
        if hit is None:
            raise ValueError("repair-order: the record %s %s %d %s @ %s on %s matches no execution the broker lists" % (r.get("coid"), r["side"], int(r["qty"]), r["ticker"], r["price"], day))
        used.add(hit["id"]); timed.append((hit["at"], i, dict(r, at=hit["at"])))
    before = [recs[i].get("coid") for i in slots]
    timed.sort(key=lambda x: x[0])
    for slot, (_, _, r) in zip(slots, timed):
        recs[slot] = r
    after = [recs[i].get("coid") for i in slots]
    d = Path(books_root) / book; p = d / "ledger.jsonl"
    bak = d / ("ledger.jsonl.bak-%s" % time.strftime("%Y%m%d-%H%M%S"))
    bak.write_bytes(p.read_bytes())
    fileio.write_text(p, "".join(json.dumps(r, sort_keys=True) + "\n" for r in recs))
    snap = d / "state.json"
    if snap.exists():
        snap.unlink()
    rec = {"t": day, "at": now_s(), "kind": "repair", "book": book, "before": before, "after": after, "backup": bak.name}
    append(root, rec)
    log("[account] repair-order %s %s: %s -> %s (the old file kept as %s, the snapshot rebuilt on the next round)" % (book, day, before, after, bak.name))
    return rec


def assign(books_root, root, book, coid, log=print):
    """AN EXECUTION THE ACCOUNT MADE ON A BOOK'S BEHALF, ATTRIBUTED TO THE BOOK (2026-09-29): the account's fill records under
    `coid` (its flatten of a short that was the book's) enter the book's ledger as fills - the same executions, marked as coming
    from the account - and the account's ledger records the assignment. Each client id is assigned once."""
    recs = read(root)
    if any(r["kind"] == "assigned" and r.get("coid") == coid for r in recs):
        raise ValueError("assign: %s was assigned already" % coid)
    fills = [r for r in recs if r["kind"] == "fill" and r.get("coid") == coid]
    if not fills:
        raise ValueError("assign: the account ledger holds no fill under %s" % coid)
    for f in fills:
        L.append(books_root, book, {"t": f["t"], "at": f.get("at", ""), "kind": "fill", "ticker": f["ticker"], "side": f["side"], "price": f["price"], "qty": f["qty"], "why": f.get("why", "flatten"), "coid": coid, "fee": f.get("fee", 0.0), "from": BOOK})
    rec = {"t": fills[-1]["t"], "at": now_s(), "kind": "assigned", "book": book, "coid": coid, "fills": len(fills), "qty": sum(int(f["qty"]) for f in fills)}
    append(root, rec)
    log("[account] assigned %s to %s: %d fills, %d shares" % (coid, book, len(fills), rec["qty"]))
    return rec


def run_commands(broker_of, books_root, root, t, log=print, books=None):
    """The new commands, executed and recorded once each: {"cmd": "flatten", "ticker"[, "book"]} | {"cmd": "repair", "book", "date"}
    | {"cmd": "assign", "book", "coid"}. A flatten with a book closes THAT BOOK's ledger position under its own client id; without
    one, the account's net position - refused when a book's ledger holds the name (`books`: the books on this account)."""
    out = []
    for c in new_commands(root):
        append(root, {"t": t, "at": now_s(), "kind": "cmd", "cmd": c})
        try:
            if c.get("cmd") == "flatten" and c.get("book"):
                bk = str(c["book"]); tk = str(c["ticker"])
                st = L.replay(bk, 0.0, L.read(books_root, bk))
                held = st.positions[tk].qty if tk in st.positions else 0
                out.append(flatten(broker_of(bk), root, tk, t, log, held=held))
            elif c.get("cmd") == "flatten":
                tk = str(c["ticker"])
                owners = [b for b in (books or []) if tk in L.replay(b, 0.0, L.read(books_root, b)).positions]   # THE ACCOUNT'S FLATTEN IS FOR A POSITION NO BOOK HOLDS: a book's position is closed as the book's, under its own id, so its ledger ends whole
                if owners:
                    raise ValueError("%s is held by book %s - flatten it as that book's (flatten&book=%s&ticker=%s)" % (tk, ", ".join(owners), owners[0], tk))
                out.append(flatten(broker_of(BOOK), root, tk, t, log))
            elif c.get("cmd") == "repair":
                out.append(repair_order(broker_of(str(c["book"])), books_root, root, str(c["book"]), str(c["date"]), log))
            elif c.get("cmd") == "assign":
                out.append(assign(books_root, root, str(c["book"]), str(c["coid"]), log))
            else:
                raise ValueError("account command %r" % c)
        except Exception as ex:
            append(root, {"t": t, "at": now_s(), "kind": "refused", "cmd": c, "reason": "%s: %s" % (type(ex).__name__, str(ex)[:400])})
            log("[account %s] %s refused: %s: %s" % (t, c, type(ex).__name__, str(ex)[:300]))
    return out


def _selftest():
    import tempfile
    from brokers.ibkr import Ibkr, _FakeClient
    ok = True

    def chk(nm, cond, note=""):
        nonlocal ok
        ok = ok and bool(cond)
        print(("PASS " if cond else "FAIL "), nm, note)
    tmp = Path(tempfile.mkdtemp(prefix="orchard-account-"))
    books_root = tmp / "books"; root = root_of(books_root)
    said = []
    # (a) FLATTEN: the account is short 657 SPHB (no book's) - a BUY 657 at market under the account's own client id, the execution recorded when listed
    fake = _FakeClient(); fake.pos_rows = [{"ticker": "SPHB", "position": "-657", "avgCost": "150.10"}]
    b = Ibkr(config="paper.json", client=fake, store=tmp / "acct.json", book=BOOK); b.client()
    rec = flatten(b, root, "SPHB", "2026-09-28", log=said.append, wait=0)
    placed = fake.placed[-1]
    chk("flatten: a short of 657 is closed with a BUY 657 MKT under account_SPHB_20260928_flatten, recorded before the fill", rec["side"] == "BUY" and rec["qty"] == 657 and rec["was"] == -657 and placed.side == "BUY" and placed.quantity == 657 and placed.order_type == "MKT" and placed.coid == "account_SPHB_20260928_flatten" and read(root)[-1]["kind"] == "flatten", str(rec) + str(placed.__dict__))
    fake.trade_rows = [{"execution_id": "f1", "order_ref": "account_SPHB_20260928_flatten", "trade_time": "20260928-14:50:03", "side": "B", "symbol": "SPHB", "price": "149.90", "size": "657", "commission": "3.3"}]
    n = settle(b, root, "2026-09-28", log=said.append)
    chk("the execution enters the account ledger as the broker lists it, with its time", n == 657 and read(root)[-1]["kind"] == "fill" and read(root)[-1]["at"] == "20260928-14:50:03" and read(root)[-1]["coid"] == "account_SPHB_20260928_flatten")
    fake.pos_rows = []
    rec2 = flatten(b, root, "SPHB", "2026-09-28", log=said.append, wait=0)
    chk("flat already: nothing placed, said and recorded", rec2["qty"] == 0 and len(fake.placed) == 1)
    fake.pos_rows = [{"ticker": "SPHB", "position": "10", "avgCost": "150.10"}]
    rec3 = flatten(b, root, "SPHB", "2026-09-28", log=said.append, wait=0)
    chk("a long is closed with a SELL, under a client id of its own (the second submission of the day: a2)", rec3["side"] == "SELL" and rec3["qty"] == 10 and fake.placed[-1].coid == "account_SPHB_20260928a2_flatten", fake.placed[-1].coid)
    fk0 = _FakeClient(); fk0.pos_rows = [{"ticker": "SPHB", "position": "-657", "avgCost": "150.10"}]
    bs = Ibkr(config="paper.json", client=fk0, store=tmp / "sp.json", book="sphb_paper"); bs.client()
    n_before = len(read(root))
    rec5 = flatten(bs, root, "SPHB", "2026-09-28", log=said.append, held=-657)
    chk("a BOOK's flatten: the book's ledger position (-657) closed with a BUY 657 MKT under the book's own client id, recorded as the book's; nothing settled here (the fill is the book's ledger's, through its own settle)",
        fk0.placed[-1].coid == "sphb_paper_SPHB_20260928_flatten" and fk0.placed[-1].side == "BUY" and fk0.placed[-1].quantity == 657 and rec5["book"] == "sphb_paper" and rec5["was"] == -657 and len(read(root)) == n_before + 1, str(rec5))
    # (b) REPAIR-ORDER: a book's day with the sell listed before the buy, the broker's executions with their times
    bk = "b1"; (books_root / bk).mkdir(parents=True)
    for r in [{"t": "2026-09-25", "kind": "done"},
              {"t": "2026-09-28", "kind": "fill", "ticker": "KLAC", "side": "SELL", "price": 185.75, "qty": 10, "why": "trail", "coid": "b1_KLAC_20260925_reentry_c0_trail", "fee": 1.04},
              {"t": "2026-09-28", "kind": "orders", "from": "2026-09-28", "orders": []},
              {"t": "2026-09-28", "kind": "fill", "ticker": "KLAC", "side": "BUY", "price": 185.61, "qty": 10, "why": "reentry", "coid": "b1_KLAC_20260925_reentry", "fee": 1.0}]:
        L.append(books_root, bk, r)
    (books_root / bk / "state.json").write_text("{}", encoding="utf-8")
    fk = _FakeClient(); fk.trade_rows = [
        {"execution_id": "k2", "order_ref": "b1_KLAC_20260925_reentry_c0_trail", "trade_time": "20260928-13:31:39", "side": "S", "symbol": "KLAC", "price": "185.75", "size": "10", "commission": "1.04"},
        {"execution_id": "k1", "order_ref": "b1_KLAC_20260925_reentry", "trade_time": "20260928-13:31:27", "side": "B", "symbol": "KLAC", "price": "185.61", "size": "10", "commission": "1.0"}]
    bb = Ibkr(config="paper.json", client=fk, store=tmp / "b1.json", book=bk); bb.client()
    st0 = L.replay(bk, 30000, L.read(books_root, bk))
    chk("before the repair the ledger replays to flat but tells it wrong: a short that never happened, then a buy that covers it (the sell was listed first)", st0.positions == {} and [r["side"] for r in L.read(books_root, bk) if r["kind"] == "fill"] == ["SELL", "BUY"])
    rec4 = repair_order(bb, books_root, root, bk, "2026-09-28", log=said.append)
    recs = L.read(books_root, bk)
    st = L.replay(bk, 30000, recs)
    chk("repair-order: the day's fills in the broker's time order, in their own slots (the orders record stays between them), each with its time; the ledger replays; the snapshot is gone; the old file kept; the account ledger says what moved",
        [r["kind"] for r in recs] == ["done", "fill", "orders", "fill"] and recs[1]["side"] == "BUY" and recs[3]["side"] == "SELL" and recs[1]["at"] == "20260928-13:31:27" and recs[3]["at"] == "20260928-13:31:39"
        and st.positions == {} and abs(st.cash - (30000 - 10 * 185.61 + 10 * 185.75 - 2.04)) < 1e-6 and not (books_root / bk / "state.json").exists()
        and any(p.name.startswith("ledger.jsonl.bak-") for p in (books_root / bk).iterdir()) and rec4["before"] == ["b1_KLAC_20260925_reentry_c0_trail", "b1_KLAC_20260925_reentry"] and rec4["after"] == ["b1_KLAC_20260925_reentry", "b1_KLAC_20260925_reentry_c0_trail"],
        str([r.get("side") for r in recs]) + str(st))
    fk.trade_rows = fk.trade_rows[:1]
    try:
        repair_order(bb, books_root, root, bk, "2026-09-28", log=said.append); chk("a record the broker does not list refuses the repair, nothing written", False)
    except ValueError as ex:
        chk("a record the broker does not list refuses the repair, nothing written", "matches no execution" in str(ex) and L.read(books_root, bk) == recs)
    # (b2) ASSIGN: the account's flatten fills attributed to the book whose short they closed
    bk2 = "b2"; (books_root / bk2).mkdir(parents=True)
    L.append(books_root, bk2, {"t": "2026-09-28", "kind": "fill", "ticker": "SPHB", "side": "SELL", "price": 150.11, "qty": 657, "why": "trail", "coid": "b2_SPHB_20260925_trail"})
    rec6 = assign(books_root, root, bk2, "account_SPHB_20260928_flatten", log=said.append)
    st2 = L.replay(bk2, 100000, L.read(books_root, bk2))
    chk("assign: the account's fill under the flatten's client id enters the book's ledger marked from the account, the book replays flat with the round trip's cash, and the account ledger records the assignment",
        rec6["qty"] == 657 and st2.positions == {} and abs(st2.cash - (100000 + 657 * 150.11 - 657 * 149.90 - 3.3)) < 1e-6 and L.read(books_root, bk2)[-1].get("from") == BOOK and read(root)[-1]["kind"] == "assigned", str(st2))
    try:
        assign(books_root, root, bk2, "account_SPHB_20260928_flatten", log=said.append); chk("a client id is assigned once", False)
    except ValueError as ex:
        chk("a client id is assigned once", "assigned already" in str(ex))
    # (c) COMMANDS: acted on once each, a refused one recorded with its reason
    (root / "commands.jsonl").write_text(json.dumps({"cmd": "flatten", "ticker": "sphb"}) + "\n" + json.dumps({"cmd": "repair", "book": bk, "date": "2026-09-27"}) + "\n" + json.dumps({"cmd": "flatten", "book": bk, "ticker": "KLAC"}) + "\n", encoding="utf-8")
    fake.pos_rows = []
    out = run_commands(lambda name: b if name == BOOK else bb, books_root, root, "2026-09-28", log=said.append, books=[bk, bk2])
    kinds = [r["kind"] for r in read(root)]
    out2 = run_commands(lambda name: b if name == BOOK else bb, books_root, root, "2026-09-28", log=said.append, books=[bk, bk2])
    chk("commands: the account flatten acted on (flat already), the repair refused (no fills that day), the book's flatten acted on (its ledger is flat: nothing placed), each recorded once; a second round finds nothing new",
        len(out) == 2 and kinds.count("cmd") == 3 and kinds.count("refused") == 1 and out[-1]["qty"] == 0 and out[-1]["book"] == bk and out2 == [] and kinds.count("cmd") == 3, str(kinds))
    L.append(books_root, bk, {"t": "2026-09-29", "kind": "fill", "ticker": "KLAC", "side": "SELL", "price": 180.0, "qty": 5, "why": "trail", "coid": "b1_KLAC_20260929_trail"})   # the book is short 5 KLAC
    queue_command(root, {"cmd": "flatten", "ticker": "KLAC"})
    out3 = run_commands(lambda name: b if name == BOOK else bb, books_root, root, "2026-09-29", log=said.append, books=[bk, bk2])
    last = read(root)[-1]
    chk("an account flatten of a name a book holds is refused and names the book: the position is closed as the book's, under its own id, never as the account's", out3 == [] and last["kind"] == "refused" and "held by book b1" in last["reason"] and len(fake.placed) == 2, str(last))
    print("RESULT:", "ALL PASS" if ok else "FAILURES")
    return ok


if __name__ == "__main__":
    sys.exit(0 if _selftest() else 1)
