# -*- coding: utf-8 -*-
"""THE IBKR BROKER (modes ibkr-paper and ibkr-live): the same orders the sim fills, placed for real through IBKR's Web API, the
fills read back from the account. Two ways in, one code path (ibind either way):
  - Self-Service OAuth (headless, the Portfolio tab's path), the mode ibkr-live: the live account's keys, settings (brokers.live_keys:
    the consumer key and tokens) with the key files in the instance's broker folder - the LIVE login (IBKR offers the self-service console
    to live logins only; the paper login is sent to an "institutional clients" page, found 2026-09-25)
  - the CLIENT PORTAL GATEWAY (IBKR's Java program on the trader's machine at https://localhost:brokers.GATEWAY_PORT, logged in as the
    paper user with the paper login's settings), the mode ibkr-paper. THE SESSION HAS ONE OWNER (2026-09-29):
    app/gateway.py --own logs in, keeps it alive and writes its fact (library/brokers/session.py); this adapter only reads the
    fact - not ready = the broker did not answer (BrokerDidNotAnswer) and the round waits - and rebuilds its client when the session's generation moved.
The account is the one the session sees (a paper account's number starts with DU).

What goes to IBKR each evening, per name (books.Order -> ibind.OrderRequest):
  a BUY STP at the level, GTC, with its children attached by parentId: a TRAIL (trailingType "%", the wiggle distance), a STP
  (the swing's own exit, or a floor), all SELL, all GTC - the children wake on the parent's fill and cancel each other
  a held position's exits - the trail as a STOP at the level the reader set at the close (2026-09-29: never IBKR's trailing order,
  which moved inside the day) and the swing's own exit - beside each other in one OCA group (isSingleGroup) - the first to fill cancels the other
  a SELL MKT with tif OPG - the market-on-open exit
Every order carries a client id (cOID) that names the book, the name, the date and the why (fields joined by "_", so a why with
a hyphen survives: alpha_ACME_20260923_reentry); the broker's own order ids are kept
beside them so an order can be modified or cancelled by what IBKR calls it. Before a book's new set is placed, its old resting
set for those names is cancelled: the trader re-derives every order every close, so the broker holds exactly the set placed last.

IBKR asks questions before accepting an order ("stop orders may fill far from the trigger price ..."); the known ones are
answered yes here, an unknown one raises - the trader halts the book rather than guess. Verify, don't assume: positions() and
fills() are what the account REPORTS; the trader reconciles its ledger against them every cycle.

Two gateway facts learned on the Portfolio tab (2026-07-13) are kept: an iserver read needs its brokerage session's accounts call
first - the client's own (client_class), so no caller can forget it - and a fresh session's first orders snapshot is often empty -
polled up to three times before it is believed.

One book per IBKR account: the account's positions are the book's; two books on one account cannot be reconciled apart."""
import json
import os
import re
import sys
import time
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import fileio
from brokers.base import Broker, BrokerDidNotAnswer, NotAcceptedYet
from brokers import session as S
import brokers
from books import Fill, Order
import books as B

ROOT = Path(__file__).resolve().parent.parent.parent
import paths
import exchange_time as XT
import env  # noqa: E402,F401                        # where this process stands: where its starter named it, else a session's own (env.stand_as)
IBKR_DIR = paths.IBKR                              # the instance's own state (2026-09-26): a verify instance never touches the live memory


MEMORY_STEM = {"ibkr-paper": "paper", "ibkr-live": "config"}   # THE ADAPTER'S MEMORY FILES' NAMES (book_<stem>_<book>.json), per mode: named when the connection was a file (paper.json, config.json) and kept, since a new name would forget the executions already seen
ACCOUNTS_FIRST = "Please query /accounts first"   # the gateway's answer to an iserver read in a brokerage session that has not had its accounts call


def _unanswered(method, ex):
    """WHY THE BROKER DID NOT ANSWER THIS REQUEST, or None when what came back is an answer, or when a write's fate is unknown. Read from
    what ibind raises (ibind.base.rest_client._request / _process_response, 0.1.23): no reply after its retries is a TimeoutError; no
    connection after its retries an ExternalBrokerError whose cause is the connection's error; an HTTP answer an ExternalBrokerError
    carrying its status_code. The session refused it - 401, or the gateway's accounts-first answer - at any method: the broker never took
    the request. No reply, no connection or a 5xx - at a question alone (GET): a write may have been taken, and is not this."""
    import requests
    from ibind.support.errors import ExternalBrokerError
    code = ex.status_code if isinstance(ex, ExternalBrokerError) else None
    if code == 401:
        return "the session is gone (401)"
    if code is not None and code >= 500 and ACCOUNTS_FIRST in str(ex):
        return "the brokerage session ended under the client: the gateway asked for its accounts call again"
    if str(method).upper() != "GET":
        return None
    if isinstance(ex, TimeoutError):
        return "no reply in time"
    if code is None and isinstance(ex, ExternalBrokerError) and isinstance(ex.__cause__, (ConnectionError, requests.ConnectionError, requests.exceptions.ChunkedEncodingError)):
        return "no connection"
    if code is not None and code >= 500:
        return "it answered %d" % code
    return None


def _needs_accounts(endpoint):
    """An iserver read the gateway serves only after its brokerage session's accounts call: every iserver path but the call itself
    and the session's own (auth/..., reauthenticate)."""
    p = str(endpoint).strip("/")
    return p.startswith("iserver/") and p != "iserver/accounts" and not p.startswith("iserver/auth/") and p != "iserver/reauthenticate"


_CLIENT_CLASS = []


def client_class():
    """THE ACCOUNTS CALL IS THE CLIENT'S (2026-11-07, both paper books 'in trouble' at 15:10:12, as on 11-03, 11-04 and
    11-05: an iserver read answered 500 "Please query /accounts first"). The gateway serves an iserver read only after its brokerage
    session's accounts call (/iserver/accounts); that call is a fact of the brokerage session, so it lives in the one client class
    every IBKR client is built from (the adapter's gateway and OAuth clients, the app server's account view): before the first
    iserver read in a session it is made, and any accounts call made is kept as the session's answer. A brokerage session ends
    under a client: IBKR ends it (13 of 13 times since 09-29 the answer came 0-29 s before the owner's next check saw the session
    'not connected'), or one is made new under an authenticated status. Either way the gateway's own answer says the call was made
    in a session that is gone: the client forgets it and the broker did not answer (BrokerDidNotAnswer) - the round waits, the owner's
    to mend, and the next read makes the call first in the session that stands. Never a caller's duty.
    THE BROKER DID NOT ANSWER IS NAMED HERE, WHERE THE ANSWER IS BORN: every request of every IBKR client passes this one class, so what
    came back is read once (_unanswered) - a request that got no answer and changed nothing at the broker raises BrokerDidNotAnswer with
    what was asked and the broker's own words; an answer, and a write whose answer did not come, are raised as they came."""
    if _CLIENT_CLASS:
        return _CLIENT_CLASS[0]
    from ibind import IbkrClient
    from ibind.support.errors import ExternalBrokerError

    class Brokerage(IbkrClient):
        _accounts = None                                 # the gateway's answer to the accounts call in the brokerage session this client is in; None = not made in it

        def accounts(self):
            """The accounts the brokerage session sees - asked once in it."""
            if self._accounts is None:
                self.request("GET", "iserver/accounts")
            return self._accounts

        def request(self, method, endpoint, *a, **k):
            path = str(endpoint).strip("/")
            if _needs_accounts(path):
                self.accounts()
            try:
                r = IbkrClient.request(self, method, endpoint, *a, **k)
            except (ExternalBrokerError, TimeoutError) as ex:
                if ACCOUNTS_FIRST in str(ex):
                    self._accounts = None                # the brokerage session the call was made in has ended
                why = _unanswered(method, ex)
                if why is None:
                    raise
                raise BrokerDidNotAnswer("%s %s: %s :: %s: %s" % (str(method).upper(), path, why, type(ex).__name__, str(ex)[:400])) from ex
            if path == "iserver/accounts":
                self._accounts = r.data
            return r

    _CLIENT_CLASS.append(Brokerage)
    return Brokerage


def oauth_client(keys, ibkr_dir):
    """THE OAUTH CLIENT (2026-10-03, one construction for the adapter's live path and the server's account view): an ibind client signed
    with the live account's keys (brokers.live_keys: the settings) and the key files in `ibkr_dir`, its keep-alive started once the object
    exists (ibind would start it inside the constructor, before the session's init - a failure there leaked the thread). The caller owns
    its lifetime."""
    from ibind.oauth.oauth1a import OAuth1aConfig
    d = Path(ibkr_dir)
    oc = OAuth1aConfig(maintain_oauth=False, access_token=keys["IBKR_LIVE_ACCESS_TOKEN"], access_token_secret=keys["IBKR_LIVE_ACCESS_TOKEN_SECRET"],
                       consumer_key=keys["IBKR_LIVE_CONSUMER_KEY"], dh_prime=(d / "dh_prime.txt").read_text().strip(),
                       encryption_key_fp=str(d / "private_encryption.pem"), signature_key_fp=str(d / "private_signature.pem"), realm=keys["IBKR_LIVE_REALM"])
    c = client_class()(use_oauth=True, oauth_config=oc)
    c.start_tickler()
    return c


def _gateway_client(port):
    """One ibind client for the Client Portal Gateway on this machine, at its port - no keep-alive thread (the owner ticks for everyone), the
    self-signed certificate's warning silenced once here instead of once per request in the log."""
    import urllib3
    urllib3.disable_warnings()
    return client_class()(host="127.0.0.1", port=str(port), cacert=False)


def _row_level(r):
    """THE ROW'S STOP LEVEL, one reader (2026-09-29): the Web API puts a stop's trigger in price, or in stop_price when price is empty - a
    child stop after its parent filled reports it there. None when the row carries neither (a market order)."""
    v = r.get("price") if r.get("price") not in (None, "") else r.get("stop_price")
    return float(v) if v not in (None, "") else None


LATE_OPEN = "At the open order can not be executed"        # IBKR's paper side, ~30 s after the bell, on an opening order whose name's auction has not printed (the trace of 2026-11-02; 27 of 27 orders fit)


def _why(coid):
    f = coid.split("_")
    return f[-1] if len(f) >= 4 else ""


_CLASS = re.compile(r"^([A-Z]+)[-.]([A-Z])$")                     # a share class after its base: BRK-B, BF-B (the data's spelling; a dot is the same word)
_CLASS_IBKR = re.compile(r"^([A-Z]+) ([A-Z])$")                    # IBKR's: BRK B, BF B


def ibkr_symbol(ticker):
    """OUR TICKER IN IBKR'S WORDS (2026-10-25: IBKR answered a share class written with a hyphen with nothing): a share class is spelled
    with a space at IBKR - BRK-B is BRK B; any other ticker is itself."""
    m = _CLASS.match(ticker)
    return "%s %s" % (m.group(1), m.group(2)) if m else ticker


def our_ticker(symbol):
    """IBKR'S SYMBOL IN OUR WORDS: the inverse - BRK B is BRK-B, as the data and the ledger spell it."""
    s = str(symbol or "")
    m = _CLASS_IBKR.match(s)
    return "%s-%s" % (m.group(1), m.group(2)) if m else s


def _answers():
    """The questions IBKR may ask that a resting stop book answers yes to; anything else is unknown and raises."""
    from ibind.client.ibkr_utils import QuestionType
    return {QuestionType.STOP_ORDER_RISKS: True, QuestionType.PRICE_PERCENTAGE_CONSTRAINT: True, QuestionType.MISSING_MARKET_DATA: True,
            QuestionType.ORDER_VALUE_LIMIT: True, QuestionType.TRIGGER_AND_FILL: True, QuestionType.ORDER_SIZE_LIMIT: True}


class Ibkr(Broker):
    _word_told = False
    def __init__(self, mode="ibkr-paper", client=None, account=None, store=None, book=None, factory=None, session=None, clock=None):
        if mode not in MEMORY_STEM:
            raise ValueError("an IBKR adapter's mode is one of %s, not %r" % (", ".join(MEMORY_STEM), mode))
        self.clock = clock or (lambda: XT.inst(XT.now()))       # the moment (the rig injects it): when IBKR takes a next-open order
        self.cal = XT.Calendar.xnys()
        self.mode = mode
        self._client = client                                    # injected for the rig; built lazily otherwise
        self._factory = factory                                  # the rig's client maker in place of ibind's (the gateway path)
        self._session = session                                  # the rig's session fact in place of the owner's file
        self._gen = None                                         # the session generation the client was built under
        self.account = account
        self.book = book                                         # SEVERAL BOOKS ON ONE ACCOUNT (2026-09-28): this adapter sees only the orders and executions whose client id carries this book's name
        stem = MEMORY_STEM[mode]
        if store:
            self.store = Path(store)
        elif book:
            self.store = IBKR_DIR / ("book_%s_%s.json" % (stem, book))   # one memory file per book: two adapters in one process must never clobber each other's seen executions
            legacy = IBKR_DIR / ("book_%s.json" % stem)
            if not self.store.exists() and legacy.exists():          # the memory from the one-book days is this book's (the first paper book): adopted once, never re-reported
                self.store.write_text(legacy.read_text(encoding="utf-8"), encoding="utf-8")
        else:
            self.store = IBKR_DIR / ("book_%s.json" % stem)
        self.mem = {"conids": {}, "orders": {}, "seen": []}
        if self.store.exists():
            self.mem.update(fileio.read_json(self.store))
        self.by_t = {}

    # ---- the session -------------------------------------------------------------------------------------------------------
    def client(self):
        """THE CLIENT FOLLOWS THE SESSION (2026-09-29): the owner (app/gateway.py --own) logs in and keeps the session; this adapter
        reads its fact - not ready = the broker cannot be asked (BrokerDidNotAnswer), the round waits, nothing here logs in, tickles or probes - and rebuilds its
        ibind client when the session's generation moved (a new brokerage session forgets the suppressed questions and the accounts
        call). The OAuth path (the live account's keys, settings) keeps its own keep-alive: that session is the client's; keys not given (or
        given in part) are settings.Missing, naming the settings and never a value."""
        if self._client is None or self._gen is not None:      # built here, not injected: it follows the session
            if self.mode == "ibkr-paper":
                f = (self._session or S.read)()
                if not S.ready(f):
                    raise BrokerDidNotAnswer("the broker session is not ready: %s" % S.phrase(f))
                if self._client is None or self._gen != f.get("generation"):
                    self._client = (self._factory or _gateway_client)(brokers.GATEWAY_PORT)
                    self._gen = f.get("generation")
                    self.account = None                          # a new session: the account it sees
                    self._suppress(self._client)
            elif self._client is None:
                self._client = oauth_client(brokers.live_keys(needed=True), IBKR_DIR)
        if self.account is None:
            accts = self._client.accounts()                              # the brokerage session's accounts, its call the client's own (client_class)
            ids = accts.get("accounts") if isinstance(accts, dict) else accts
            ids = [a if isinstance(a, str) else a.get("accountId") or a.get("id") for a in (ids or [])]
            want = [a for a in ids if a and (a.startswith("DU") == (self.mode == "ibkr-paper"))]
            if len(want) != 1:
                raise RuntimeError("%s: expected one %s account, the consumer sees %s" % (self.mode, "paper" if self.mode == "ibkr-paper" else "live", ids))
            self.account = want[0]
        return self._client

    def _save(self):
        fileio.write_json(self.store, self.mem, indent=1, sort_keys=True)

    def conid(self, ticker):
        """IBKR's contract id for a US-listed stock or ETF, asked once and kept."""
        if ticker in self.mem["conids"]:
            return self.mem["conids"][ticker]
        sym = ibkr_symbol(ticker)                                 # the lookup in IBKR's words; the memory in ours
        res = self.client().security_stocks_by_symbol(sym).data
        rows = res.get(sym) or res.get(sym.upper()) or []
        pick = None
        for r in rows:
            for c in r.get("contracts", []):
                if c.get("isUS", True) and (c.get("exchange") in ("NYSE", "NASDAQ", "ARCA", "AMEX", "BATS", "SMART", None)):
                    pick = c.get("conid"); break
            if pick:
                break
        if not pick:
            raise RuntimeError("no US contract for %s: %s" % (ticker, rows[:2]))
        self.mem["conids"][ticker] = int(pick); self._save()
        return int(pick)

    # ---- orders ------------------------------------------------------------------------------------------------------------
    def _suppress(self, c):
        """THE KNOWN QUESTIONS, ANSWERED ONCE PER SESSION (2026-09-25 08:08 UTC on the paper account: the bracket's placement looped
        on o354 - "You are submitting an order without market data" - eight replies of yes and the same question back, outside
        trading hours; the order sat Inactive). IBKR suppresses a question for the brokerage session on request: the two this
        book always answers yes to are suppressed when the client opens - o354 (no market data) and o10331 (stop orders may fill
        far from the trigger). The reply loop in _submit stays for anything else. A refusal here is not fatal: the loop still runs."""
        try:
            c.post("iserver/questions/suppress", params={"messageIds": ["o354", "o10331"]})
        except Exception:
            pass

    def _requests(self, od):
        """One books.Order -> [OrderRequest], from the one definition of the rows IBKR gets (books.ibkr_rows): the parent - a STOP at the
        fixed price the reader set at the close (a trail included: IBKR's own trailing order moved inside the day, which the studied
        rule never did), a market-on-open as MKT OPG, a market order as MKT DAY - then its children as stops by parentId."""
        from ibind import OrderRequest
        cid = self.conid(od.ticker); acct = self.account
        reqs = []
        for r in B.ibkr_rows(B.to_dict(od)):
            if r["type"] == "MKT":
                reqs.append(OrderRequest(conid=cid, side=r["side"], quantity=r["qty"], order_type="MKT", acct_id=acct, tif=r["tif"], coid=r["coid"], parent_id=r["parent"]))
            else:
                reqs.append(OrderRequest(conid=cid, side=r["side"], quantity=r["qty"], order_type="STP", acct_id=acct, price=r["level"], tif=r["tif"], coid=r["coid"], parent_id=r["parent"]))
        return reqs

    def place(self, t, orders, at):
        if any(od.type == "MOO" for od in orders) and not opg_open(self.clock(), self.cal):
            raise NotAcceptedYet("staged: IBKR takes a next-open order outside the session, from %d minutes after the close - the set goes "
                                 "out then, nothing at IBKR is touched now" % OPG_AFTER_CLOSE)
        c = self.client()
        tickers = sorted({od.ticker for od in orders})
        self.cancel(tickers)                                     # the set placed last is gone; the new set is the whole truth
        try:
            self._place_each(c, t, tickers, orders)
        finally:
            self._save()                                         # what IBKR took before a refusal is remembered

    def _place_each(self, c, t, tickers, orders):
        for tk in tickers:
            reqs = [r for od in orders if od.ticker == tk for r in self._requests(od)]
            tops = [r for r in reqs if r.parent_id is None and r.side == "SELL" and r.order_type == "STP"]   # A HELD POSITION'S EXITS, one cancelling the other; a resize at the open is not of the group (2026-09-29: its fill must not cancel the exits)
            if len(tops) > 1:
                for r in tops:
                    r.is_single_group = True                     # a held position's two exits (two orders, one name): one cancels the other
            for row in self._submit(c, reqs):
                oid = row.get("order_id") or row.get("orderId"); lo = row.get("local_order_id") or row.get("localOrderId")
                if oid:
                    self.mem["orders"][str(lo or oid)] = {"id": str(oid), "ticker": tk, "t": t}

    def _submit(self, c, reqs):
        """POST the orders, answer IBKR's questions one by one - a known question yes, an unknown one raises - and return the
        acknowledgement rows. Done here rather than by ibind's place_order because the gateway rejects a reply that follows its
        question instantly ("reply id not found", seen 2026-09-25 on the paper account); half a second between them and it takes it."""
        from ibind.client.ibkr_utils import parse_order_request, find_answer
        if hasattr(c, "place_order") and not hasattr(c, "post"):                  # the rig's fake client speaks place_order only
            res = c.place_order(reqs, _answers(), self.account).data
            if isinstance(res, dict) and "error" in res:
                raise refusal(res["error"], reqs)
            return res or []
        res = c.post("iserver/account/%s/orders" % self.account, params={"orders": [parse_order_request(r) for r in reqs]}).data
        for _ in range(8):
            if isinstance(res, dict) and "error" in res:
                raise refusal(res["error"], reqs)
            if not (isinstance(res, list) and res and "message" in res[0]):
                return res if isinstance(res, list) else [res]
            q = " ".join(res[0]["message"]).strip().replace(chr(10), " ")
            if not find_answer(q, _answers()):
                raise RuntimeError("IBKR asked a question this book does not answer: %r" % q)
            time.sleep(0.6)
            for attempt in range(3):
                try:
                    res = c.post("iserver/reply/%s" % res[0]["id"], params={"confirmed": True}).data; break
                except Exception as ex:
                    if attempt == 2 or "reply id not found" not in str(ex):
                        raise
                    time.sleep(1.0)
        raise RuntimeError("IBKR kept asking: %r" % res)

    def mine(self, coid):
        """Is this client id this book's? Without a book name the adapter is the account's one book and everything is its."""
        return (not self.book) or str(coid).startswith(self.book + "_")

    def _live(self):
        """This book's live orders (the account's, polled up to three times - a fresh session's first snapshot is often empty - then
        kept to the ones whose client id is this book's)."""
        c = self.client()
        said = []
        for attempt in range(4):
            res = c.live_orders(force=(attempt == 0), account_id=self.account).data   # force once (a fresh snapshot), then read the snapshot it builds - the first read of a session is often empty
            rows = (res or {}).get("orders") or []
            said.append(((res or {}).get("snapshot"), len(rows)))
            if rows or attempt == 3:
                if rows and (attempt > 0 or not Ibkr._word_told):   # THE ORDERS' OWN WORD, THE EVIDENCE (2026-11-04): IBKR's reply says `snapshot` beside its orders; before this poll may read it instead of guessing from emptiness, what it says when orders do rest, and when an empty read came first (each read: its word, its rows)
                    Ibkr._word_told = True
                    print("[ibkr] the orders' word, read by read after a force: %s" % said, flush=True)
                return [r for r in rows if self.mine(r.get("order_ref") or r.get("orderRef") or "")]
            time.sleep(1.5)
        return []

    def order_ends(self, coids):
        """IBKR'S WORD ON THESE ORDERS AS IT LISTS THEM NOW (2026-11-04): {client id: {status, filled, reason, late_open}}; an order it does not list has no word. `reason`: IBKR's own
        words when its system cancelled the order; late_open: it did so because the name's opening auction had not printed. A read."""
        want, out = set(coids), {}
        for r in self._live():
            coid = str(r.get("order_ref") or r.get("orderRef") or "")
            if coid in want:
                reason = " ".join(str(r.get("order_cancellation_by_system_reason") or "").split())
                status = str(r.get("status") or "")
                out[coid] = {"status": status, "filled": int(float(r.get("filledQuantity") or 0)), "reason": reason, "late_open": status.lower() == "cancelled" and LATE_OPEN in reason}
        return out

    def send(self, t, order):
        """ONE ORDER NOW, BESIDE WHAT RESTS (2026-11-04): nothing of the name's set is replaced, as place's whole set does. What IBKR took is remembered."""
        c = self.client()
        try:
            self._place_each(c, t, [order.ticker], [order])
        finally:
            self._save()

    def resting(self):
        out = []
        for r in self._live():
            st = (r.get("status") or "").lower()
            if st in ("filled", "cancelled", "inactive"):
                continue
            coid = str(r.get("order_ref") or r.get("orderRef") or "")
            out.append(Order(ticker=our_ticker(r.get("ticker") or ""), side=str(r.get("side") or "").upper(), type=str(r.get("orderType") or r.get("origOrderType") or ""), level=_row_level(r),
                             qty=int(float(r.get("remainingQuantity") or r.get("totalSize") or 0)), why=_why(coid), coid=coid))
        return out

    def cancel(self, tickers):
        """Every resting order of ours for these names: the parents first (IBKR cancels their children with them), then any
        orphan; an order IBKR reports already filled or cancelled by the time we ask is not an error. An INACTIVE order is ours
        too (the first night, 2026-09-25: a bracket IBKR held inactive on an unanswered question sat there blocking its client id;
        the cancel's answer "Order is inactive" means it is gone)."""
        c = self.client(); want = set(tickers)
        rows = [r for r in self._live() if (r.get("status") or "").lower() not in ("filled", "cancelled") and our_ticker(r.get("ticker") or "") in want]   # THE ROW'S TICKER (2026-09-29): a parse of the client id read the second word of a book name with an underscore as the ticker and cancelled nothing - the double sell of 09-28
        for r in sorted(rows, key=lambda r: 1 if r.get("parentId") else 0):
            try:
                c.cancel_order(str(r["orderId"]), self.account)
            except Exception as ex:
                if "filled or canceled" in str(ex) or "is inactive" in str(ex):
                    continue
                raise

    def cancel_orders(self, coids):
        """These live orders of ours, by client id (the reconcile's extras, 2026-09-29): cancelled one by one; one gone by the time
        we ask (filled, cancelled, inactive) is not an error."""
        c = self.client(); want = set(coids)
        for r in self._live():
            coid = str(r.get("order_ref") or r.get("orderRef") or "")
            if coid not in want or (r.get("status") or "").lower() in ("filled", "cancelled") or r.get("orderId") is None:
                continue
            try:
                c.cancel_order(str(r["orderId"]), self.account)
            except Exception as ex:
                if "filled or canceled" in str(ex) or "is inactive" in str(ex):
                    continue
                raise

    # ---- what happened -----------------------------------------------------------------------------------------------------
    def executions(self, days=3):
        """Every execution IBKR lists for the last `days`, reported or not, as plain facts: {id, coid, t, ticker, side, price, qty, why, fee}.
        A read that touches no memory - the trader uses it to learn a fact about a fill it already recorded (its fee, 2026-09-26)."""
        c = self.client()
        out = []
        for r in c.trades(days=str(days), account_id=self.account).data or []:
            ex = str(r.get("execution_id") or r.get("executionId") or "")
            coid = str(r.get("order_ref") or r.get("orderRef") or "")
            if not ex or not self.mine(coid):
                continue
            day = str(r.get("trade_time") or r.get("tradeTime") or "")[:8]
            day = "%s-%s-%s" % (day[:4], day[4:6], day[6:8]) if len(day) == 8 else ""
            out.append({"id": ex, "coid": coid, "t": day, "at": str(r.get("trade_time") or r.get("tradeTime") or ""), "ticker": our_ticker(r.get("symbol") or r.get("ticker") or ""), "side": "BUY" if str(r.get("side") or "").upper().startswith("B") else "SELL",
                        "price": float(r.get("price") or 0), "qty": int(float(r.get("size") or 0)), "why": _why(coid), "fee": abs(float(r.get("commission") or 0)),
                        "fields": sorted(r.keys())})                     # the row's own field names: when no commission shows up, the log says what IBKR did send
        return out

    def settle(self, t):
        """The executions IBKR reports (the last few days), not yet seen, dated by their trade time -> the NEW Fill records for t,
        each execution reported to the caller once (fills(t) keeps every fill of t seen by this process; an execution dated another
        day is kept under its own date and returned when that date is asked)."""
        c = self.client()
        rows = c.trades(days="3", account_id=self.account).data or []
        new = []
        for r in rows:
            ex = str(r.get("execution_id") or r.get("executionId") or "")
            coid = str(r.get("order_ref") or r.get("orderRef") or "")
            if not ex or ex in self.mem["seen"] or not self.mine(coid):
                continue
            day = str(r.get("trade_time") or r.get("tradeTime") or "")[:8]
            day = "%s-%s-%s" % (day[:4], day[4:6], day[6:8]) if len(day) == 8 else t
            side = "BUY" if str(r.get("side") or "").upper().startswith("B") else "SELL"
            new.append(Fill(t=day, ticker=our_ticker(r.get("symbol") or r.get("ticker") or ""), side=side, price=float(r.get("price") or 0), qty=int(float(r.get("size") or 0)), why=_why(coid), coid=coid,
                            fee=abs(float(r.get("commission") or 0)), at=str(r.get("trade_time") or r.get("tradeTime") or "")))   # THE FEE, as IBKR reports it per execution (2026-09-26); THE TIME it stamps
            self.mem["seen"].append(ex)
        self.mem["seen"] = self.mem["seen"][-2000:]; self._save()
        new.sort(key=lambda f: f.at)                              # IN TIME ORDER (2026-09-28): IBKR's list is not chronological - a name's sell came before its buy - and the ledger takes fills in the order they happened
        for f in new:
            self.by_t.setdefault(f.t, []).append(f)
        return [f for f in new if f.t == t]

    def fills(self, t):
        return list(self.by_t.get(t, []))

    def view(self):
        """WHAT IBKR SAYS RIGHT NOW (2026-09-25: a price above a buy stop, and no fill to say why): every order of the
        account with IBKR's own status, today's executions, and the positions - a READ that touches none of the adapter's memory
        (settle() is the one that marks executions seen; this never does). Intraday the truth about a book lives at the broker,
        and this is how the trader machine's server asks for it when the laptop asks the server."""
        c = self.client()
        orders = []
        for r in self._live():
            coid = str(r.get("order_ref") or r.get("orderRef") or "")
            price = _row_level(r)                                                                  # one reader of the row's level (2026-09-29)
            orders.append({"coid": coid, "ibkr_id": r.get("orderId"), "parent": r.get("parentId"), "ticker": our_ticker(r.get("ticker") or ""), "side": str(r.get("side") or "").upper(),   # in OUR words (2026-10-27): the view is read against the ledger - a share class in IBKR's spelling left a buy unmatched, subtracted twice
                           "type": str(r.get("orderType") or r.get("origOrderType") or ""), "level": float(price) if price not in (None, "") else None,
                           "qty": int(float(r.get("totalSize") or r.get("remainingQuantity") or 0)), "filled": int(float(r.get("filledQuantity") or 0)),
                           "avg": float(r["avgPrice"]) if r.get("avgPrice") not in (None, "") else None, "status": str(r.get("status") or ""), "why": _why(coid)})
        fills = []
        today = XT.today().replace("-", "")                  # the exchange date now: an execution is today's by its trade time
        for r in c.trades(days="3", account_id=self.account).data or []:
            coid = str(r.get("order_ref") or r.get("orderRef") or "")
            if not str(r.get("trade_time") or r.get("tradeTime") or "").startswith(today) or not self.mine(coid):
                continue
            fills.append({"id": str(r.get("execution_id") or r.get("executionId") or ""), "coid": coid, "ticker": our_ticker(r.get("symbol") or r.get("ticker") or ""),
                          "side": "BUY" if str(r.get("side") or "").upper().startswith("B") else "SELL", "price": float(r.get("price") or 0), "qty": int(float(r.get("size") or 0)),
                          "at": str(r.get("trade_time") or r.get("tradeTime") or ""), "why": _why(coid), "fee": abs(float(r.get("commission") or 0))})
        pos = {}
        for r in self._position_rows():
            q = int(float(r.get("position") or 0))
            if q:
                mk = r.get("mktPrice")
                pos[our_ticker(r.get("ticker") or r.get("contractDesc") or "")] = {"qty": q, "avg": float(r.get("avgCost") or r.get("avgPrice") or 0),
                                                                          "mark": float(mk) if mk not in (None, "") else None,
                                                                          "unrealized": float(r["unrealizedPnl"]) if r.get("unrealizedPnl") not in (None, "") else None}
        summ = c.portfolio_summary(self.account).data or {}                     # the account's values as IBKR marks them (portfolio/{account}/summary: {key: {amount, currency}})

        def amt(k):
            v = summ.get(k)
            return float(v["amount"]) if isinstance(v, dict) and v.get("amount") not in (None, "") else None
        values = {"net_liq": amt("netliquidation"), "cash": amt("totalcashvalue"), "unrealized": amt("unrealizedpnl"), "realized": amt("realizedpnl")}
        return {"at": time.strftime("%Y-%m-%d %H:%M:%S"), "account": self.account, "orders": orders, "fills": fills, "positions": pos, "values": values}

    def _position_rows(self):
        """The account's position rows - asked up to four times: the gateway's portfolio service answers 500 ("xcredserv comm
        failed") now and then (paper account, 2026-09-25); a persistent failure raises, and the trader halts rather than guess."""
        c = self.client()
        for attempt in range(4):
            try:
                return c.positions(self.account).data or []
            except Exception:
                if attempt == 3:
                    raise
                time.sleep(2.0 * (attempt + 1))
        return []

    def quote(self, tickers):
        """The last price of each name, {ticker: price or None}, from IBKR's market data snapshot (field 31; the first request of a
        session primes the subscription, so it is asked twice). A conid not yet in memory is looked up and kept in THIS process only
        - never written to the memory file, which belongs to the trader's adapter."""
        if not tickers:
            return {}
        c = self.client()
        cache = getattr(self, "_conid_cache", None)
        if cache is None:
            cache = self._conid_cache = {}
        conids = {}
        for tk in tickers:
            cid = self.mem["conids"].get(tk) or cache.get(tk)
            if cid is None:
                sym = ibkr_symbol(tk)
                res = c.security_stocks_by_symbol(sym).data
                rows = res.get(sym) or res.get(sym.upper()) or []
                for r in rows:
                    for ct in r.get("contracts", []):
                        if ct.get("isUS", True) and (ct.get("exchange") in ("NYSE", "NASDAQ", "ARCA", "AMEX", "BATS", "SMART", None)):
                            cid = int(ct.get("conid")); break
                    if cid:
                        break
                if cid:
                    cache[tk] = cid
            if cid:
                conids[str(cid)] = tk
        out = {tk: None for tk in tickers}
        if not conids:
            return out
        rows = []
        for _ in range(2):
            rows = c.live_marketdata_snapshot(list(conids), ["31"]).data or []
            if any(str(r.get("31") or "").strip() for r in rows):
                break
            time.sleep(0.6)
        for r in rows:
            tk = conids.get(str(r.get("conid")))
            raw = str(r.get("31") or "").strip().lstrip("CHch")          # C = the closing price outside hours, H = halted: the number is the price either way
            if tk and raw:
                try:
                    out[tk] = float(raw.replace(",", ""))
                except ValueError:
                    pass
        return out

    def positions(self):
        """What the account holds: {ticker: (quantity, average cost)}."""
        rows = self._position_rows()
        out = {}
        for r in rows or []:
            q = int(float(r.get("position") or 0))
            if q:
                out[our_ticker(r.get("ticker") or r.get("contractDesc") or "")] = (q, float(r.get("avgCost") or r.get("avgPrice") or 0))
        return out


OPG_AFTER_CLOSE = 300 * XT.NS                                     # five minutes: IBKR answered next-open orders with "Exchange is closed" at 16:03-16:04 and took them at 16:06-16:08 (2026-09-28..30)


def opg_open(t, cal):
    """STAGED NEXT-OPEN ORDERS (the industry's staged state): does IBKR take a market-on-open (MKT OPG) at
    instant t? Not while a regular session is open ("At the open order can not be executed", 2026-10-02 09:50), nor in the minutes just
    after its close ("Exchange is closed"); at any other time yes. The rule of the venue, in one place - a set holding such an order is
    staged until then (place raises NotAcceptedYet; the ledger holds it and the reconcile hands it over again)."""
    if XT.session_at(cal, t) is not None:
        return False
    k = cal.last_closed(t)
    return k is None or t >= cal.closes[k] + OPG_AFTER_CLOSE


def refusal(err, reqs):
    """IBKR's refusal of a batch, as the trader must read it: on a batch holding a next-open order (MKT OPG), "Exchange is closed"
    (just after the close) and "At the open order can not be executed" (in the session) are NOT ACCEPTED YET - IBKR takes the same
    order outside the session (base.NotAcceptedYet; opg_open stages it before IBKR is asked - this is the backstop); any other
    refusal, those answers to a same-day market order included, is a refusal."""
    low = str(err).lower()
    if ("exchange is closed" in low or "at the open order can not be executed" in low) and any(getattr(r, "tif", None) == "OPG" for r in reqs):
        return NotAcceptedYet("IBKR does not take this next-open order now: %s" % str(err).strip())
    return RuntimeError("IBKR refused the order: %s" % err)


class _FakeClient:
    """A recorded IBKR for the rig: answers with the shapes the Web API gives, remembers what was placed."""
    def __init__(self):
        self.placed = []; self.cancelled = []; self.orders_rows = []; self.trade_rows = []; self.pos_rows = []; self.n = 100
    class _R:
        def __init__(self, d): self.data = d
    def accounts(self): return {"accounts": ["DU1234567"]}
    def security_stocks_by_symbol(self, q): return self._R({q: ([{"contracts": [{"conid": 100001, "exchange": "ARCA", "isUS": True}]}] if q == "ACME" else [{"contracts": [{"conid": 100002, "exchange": "NYSE", "isUS": True}]}] if q == "ORCA B" else [])})   # IBKR answers an unknown symbol with nothing; Berkshire's class B only by its own spelling (2026-10-25)
    def place_order(self, reqs, answers, account_id=None):
        rows = []
        for r in reqs:
            self.n += 1; self.placed.append(r); rows.append({"order_id": str(self.n), "local_order_id": r.coid})
            self.orders_rows.append({"orderId": self.n, "order_ref": r.coid, "ticker": "ACME", "side": r.side, "orderType": r.order_type, "price": r.price, "remainingQuantity": r.quantity, "status": "Submitted"})
        return self._R(rows)
    def live_orders(self, filters=None, force=None, account_id=None): return self._R({"orders": list(self.orders_rows)})
    def cancel_order(self, oid, account_id=None):
        self.cancelled.append(oid); self.orders_rows = [r for r in self.orders_rows if str(r["orderId"]) != str(oid)]; return self._R({"msg": "ok"})
    def trades(self, days=None, account_id=None): return self._R(list(self.trade_rows))
    def positions(self, account_id=None, **k): return self._R(list(self.pos_rows))
    def live_marketdata_snapshot(self, conids, fields): self.snap_calls = getattr(self, "snap_calls", 0) + 1; return self._R([{"conid": int(c), "31": ("C53.50" if self.snap_calls > 1 else "")} for c in conids])
    def portfolio_summary(self, account_id=None): return self._R({"netliquidation": {"amount": 100207.5, "currency": "USD"}, "totalcashvalue": {"amount": -32.1, "currency": "USD"}, "unrealizedpnl": {"amount": 59.13, "currency": "USD"}, "realizedpnl": {"amount": "", "currency": "USD"}})
    def start_tickler(self): self.tickled = True            # never called on the gateway path (the owner ticks for everyone)


_SAT = lambda: XT.et("2026-10-03", "12:00")                          # the rigs' clock: a Saturday noon, IBKR takes next-open orders


def _selftest():
    import scratch
    ok = True
    def chk(nm, cond, note=""):
        nonlocal ok
        ok = ok and bool(cond)
        print(("PASS " if cond else "FAIL "), nm, note)
    # THE TRACE OF 2026-11-02: IBKR's own rows for a paper mix's opening buys at the bell and after it
    trace_row = lambda status, reason=None: dict({"orderId": 1000000001, "order_ref": "alpha_EXO_20261030.s0_follow", "ticker": "EXO", "side": "BUY", "orderType": "Market", "origOrderType": "MARKET", "timeInForce": "OPEN", "filledQuantity": 0.0, "remainingQuantity": 12.0, "totalSize": 12.0, "status": status}, **({"order_cancellation_by_system_reason": reason} if reason else {}))
    fake_w = _FakeClient(); bw = Ibkr(mode="ibkr-paper", clock=lambda: 0, client=fake_w, store=Path(scratch.folder(prefix="orchard-ibkr-")) / "w.json", book="alpha")
    words_w = []
    for row_w in (trace_row("PreSubmitted"), trace_row("Submitted"), trace_row("Cancelled", "Cancelled by System:\nAt the open order can not be executed."), trace_row("Cancelled")):
        fake_w.orders_rows = [row_w, dict(row_w, order_ref="beta_EXO_x_follow")]
        words_w.append(bw.order_ends(["alpha_EXO_20261030.s0_follow", "alpha_FERN_20261030.s0_follow"]))
    chk("IBKR'S WORD ON AN OPENING ORDER, by the trace of 2026-11-02: working twice; its system's cancel says why and that the auction was late; a cancel with no system's reason (ours) is not; another book's row and an order not listed have no word",
        [w["alpha_EXO_20261030.s0_follow"]["status"] for w in words_w] == ["PreSubmitted", "Submitted", "Cancelled", "Cancelled"] and [w["alpha_EXO_20261030.s0_follow"]["late_open"] for w in words_w] == [False, False, True, False]
        and words_w[2]["alpha_EXO_20261030.s0_follow"]["reason"] == "Cancelled by System: At the open order can not be executed." and all(set(w) == {"alpha_EXO_20261030.s0_follow"} for w in words_w), words_w)
    fake_s = _FakeClient(); fake_s.orders_rows = [{"orderId": 7, "order_ref": "alpha_ACME_1_turn", "ticker": "ACME", "side": "SELL", "orderType": "Stop", "status": "Submitted", "remainingQuantity": 5}]
    bs_s = Ibkr(mode="ibkr-paper", clock=lambda: 0, client=fake_s, store=Path(scratch.folder(prefix="orchard-ibkr-")) / "s2.json", book="alpha")
    bs_s.mem["conids"]["ACME"] = 100001
    bs_s.send("2026-11-02", Order(ticker="ACME", side="BUY", type="MKT", level=None, qty=5, why="follow", coid="alpha_ACME_1r_follow"))
    chk("send: one market order for the day, nothing of the name's set cancelled, IBKR's id remembered", fake_s.cancelled == [] and [(r.order_type, r.tif, r.quantity, r.coid) for r in fake_s.placed] == [("MKT", "DAY", 5, "alpha_ACME_1r_follow")] and "alpha_ACME_1r_follow" in bs_s.mem["orders"], (fake_s.cancelled, fake_s.placed))
    fake = _FakeClient(); store = Path(scratch.folder(prefix="orchard-ibkr-")) / "mem.json"
    b = Ibkr(mode="ibkr-paper", clock=_SAT, client=fake, store=store)
    b.client()
    chk("the paper consumer's one DU account is chosen", b.account == "DU1234567" and b.mode == "ibkr-paper")
    buy = Order(ticker="ACME", side="BUY", type="STP", level=52.1493, qty=640, why="re-entry", coid="gamma_ACME_20260923_reentry",
                children=[{"side": "SELL", "type": "TRAIL", "level": None, "pct": 0.0094, "floor": 50.0, "why": "trail", "qty": 640}, {"side": "SELL", "type": "STP", "level": 47.817, "pct": None, "floor": None, "why": "swing-end", "qty": 640}])
    b.place("2026-09-23", [buy], "20260101-16:00:00")
    p = fake.placed
    kinds = [(r.order_type, r.side, r.price, r.trailing_amt, r.trailing_type, r.parent_id, r.tif) for r in p]
    chk("a bracketed buy goes to IBKR as a BUY STP at the level (2 dp), GTC, with two STP children by parentId: the entry day's protection at max(level x (1 - 0.94 %), the floor 50) = 51.66, and the swing-end at 47.82 (IBKR attaches no trail to a stop-market parent)",
        kinds == [("STP", "BUY", 52.15, None, None, None, "GTC"), ("STP", "SELL", 51.66, None, None, buy.coid, "GTC"), ("STP", "SELL", 47.82, None, None, buy.coid, "GTC")], str(kinds))
    chk("the conid was asked once and kept; IBKR's order ids are kept by our client ids", b.mem["conids"] == {"ACME": 100001} and set(b.mem["orders"]) >= {buy.coid} and store.exists())
    cidB = b.conid("ORCA-B")
    fake.pos_rows.append({"ticker": "ORCA B", "position": "4", "avgCost": "200.0"})
    chk("A SHARE CLASS IN IBKR'S WORDS (2026-10-25): ORCA-B is looked up as ORCA B and kept under our ticker; IBKR's rows spell it ORCA B and come back as ORCA-B (positions); BF-B / BF B the same; GILD is itself both ways",
        cidB == 100002 and b.mem["conids"].get("ORCA-B") == 100002 and "ORCA B" not in b.mem["conids"] and b.positions().get("ORCA-B") == (4, 200.0) and "ORCA B" not in b.positions()
        and ibkr_symbol("BF-B") == "BF B" and our_ticker("BF B") == "BF-B" and ibkr_symbol("ORCA.B") == "ORCA B" and ibkr_symbol("GILD") == "GILD" and our_ticker("GILD") == "GILD", str((cidB, b.mem["conids"], b.positions())))
    fake.pos_rows.pop()
    held = [Order(ticker="ACME", side="SELL", type="TRAIL", level=51.0, qty=640, why="trail", pct=0.0094, coid="gamma_ACME_20260924_trail"), Order(ticker="ACME", side="SELL", type="STP", level=49.5, qty=640, why="turn-exit", coid="gamma_ACME_20260924_turnexit")]
    n_before = len(fake.cancelled); fake.placed = []
    b.place("2026-09-24", held, "20260101-16:00:00")
    chk("placing the next set first cancels the name's resting set (the three orders of the night before), then places the held position's two exits in one OCA group - the trail starting at its level",
        len(fake.cancelled) - n_before == 3 and len(fake.placed) == 2 and all(r.is_single_group for r in fake.placed) and fake.placed[0].order_type == "STP" and fake.placed[0].price == 51.0 and fake.placed[1].price == 49.5,
        "cancelled %d, placed %d, single group %s" % (len(fake.cancelled) - n_before, len(fake.placed), [r.is_single_group for r in fake.placed]))
    moo = Order(ticker="ACME", side="SELL", type="MOO", level=None, qty=640, why="swing-end", coid="gamma_ACME_20260925_swingend")
    fake.placed = []
    b.place("2026-09-25", [B.Order(ticker="ACME", side="SELL", type="STP", level=51.0, qty=640, why="trail", coid="b_ACME_20260926_trail"), B.Order(ticker="ACME", side="SELL", type="STP", level=49.5, qty=640, why="turn-exit", coid="b_ACME_20260926_turnexit"),
                          B.Order(ticker="ACME", side="BUY", type="MOO", level=None, qty=50, why="resize", coid="b_ACME_20260926_resize")], "20260101-16:00:00")
    chk("a held position's two exits beside a resize at the open: the exits are the one-cancels-the-other group, the resize stands outside it (its fill at the open must not cancel the exits)",
        len(fake.placed) == 3 and [(r.order_type, bool(getattr(r, "is_single_group", False))) for r in fake.placed] == [("STP", True), ("STP", True), ("MKT", False)], str([(r.order_type, getattr(r, "is_single_group", None)) for r in fake.placed]))
    fake.placed = []; b.place("2026-09-25", [moo], "20260101-16:00:00")
    chk("a market-on-open exit is a MKT with tif OPG", fake.placed[0].order_type == "MKT" and fake.placed[0].tif == "OPG")
    fake.trade_rows = [{"execution_id": "e1", "order_ref": buy.coid, "trade_time": "20260924-14:31:02", "side": "B", "symbol": "ACME", "price": "52.20", "size": "640", "commission": "3.2"},
                       {"execution_id": "e2", "order_ref": buy.coid + "_c0_trail", "trade_time": "20260924-19:02:11", "side": "S", "symbol": "ACME", "price": "53.90", "size": "640", "commission": "-3.2"}]
    f1 = b.settle("2026-09-24"); f2 = b.settle("2026-09-24")
    chk("executions become fills dated by their trade time, with the why from our client id; an execution already reported is not reported twice (a second settle of the date returns nothing new; fills(t) keeps them)",
        [(f.side, f.price, f.qty, f.why, f.t) for f in f1] == [("BUY", 52.2, 640, "reentry", "2026-09-24"), ("SELL", 53.9, 640, "trail", "2026-09-24")] and f2 == [] and b.fills("2026-09-24") == f1 and b.mem["seen"] == ["e1", "e2"] and [f.fee for f in f1] == [3.2, 3.2], str(f1))
    chk("the fee rides on the fill as IBKR reports it (a negative sign on their side is still a cost)", [f.fee for f in f1] == [3.2, 3.2])
    fake.pos_rows = [{"ticker": "ACME", "position": "640", "avgCost": "52.2", "mktPrice": "53.47", "unrealizedPnl": "812.8"}]
    chk("positions are what the account reports", b.positions() == {"ACME": (640, 52.2)})
    fake.orders_rows = [{"orderId": 7, "order_ref": buy.coid, "ticker": "ACME", "side": "BUY", "orderType": "STP", "price": "", "stop_price": "52.15", "totalSize": "640", "filledQuantity": "640", "avgPrice": "52.67", "status": "Filled"},
                        {"orderId": 8, "order_ref": buy.coid + "_c0_trail", "parentId": 7, "ticker": "ACME", "side": "SELL", "orderType": "STP", "price": "50.72", "remainingQuantity": "640", "status": "PreSubmitted"}]
    _today = XT.today().replace("-", "")
    fake.trade_rows = fake.trade_rows + [{"execution_id": "e3", "order_ref": buy.coid, "trade_time": _today + "-13:30:01", "side": "B", "symbol": "ACME", "price": "52.67", "size": "640", "commission": "3.2"}]
    seen_before = list(b.mem["seen"])
    v = b.view()
    chk("view(): IBKR's orders with their own status (a stop's level from stop_price when price is empty), today's executions, the positions",
        [(o["coid"], o["type"], o["level"], o["filled"], o["avg"], o["status"]) for o in v["orders"]] == [(buy.coid, "STP", 52.15, 640, 52.67, "Filled"), (buy.coid + "_c0_trail", "STP", 50.72, 0, None, "PreSubmitted")]
        and [f["id"] for f in v["fills"]] == ["e3"] and v["fills"][0]["price"] == 52.67 and v["fills"][0]["at"] == _today + "-13:30:01" and v["positions"] == {"ACME": {"qty": 640, "avg": 52.2, "mark": 53.47, "unrealized": 812.8}}, str(v)[:300])
    chk("view() keeps today's executions only (e1/e2 of 2026-09-24 are not today's)", all(f["at"].startswith(_today) for f in v["fills"]))
    chk("view() carries the fee per execution", v["fills"][0]["fee"] == 3.2)
    _bc = buy.coid.replace("ACME", "ORCA-B")                                          # A SHARE CLASS IN IBKR'S WORDS, in the view too (2026-10-27: a paper mix's first day read -1.9 % for +0.4 %)
    fake.orders_rows = fake.orders_rows + [{"orderId": 9, "order_ref": _bc, "ticker": "ORCA B", "side": "BUY", "orderType": "MKT", "price": "", "totalSize": "4", "filledQuantity": "4", "avgPrice": "242.75", "status": "Filled"}]
    fake.trade_rows = fake.trade_rows + [{"execution_id": "e4", "order_ref": _bc, "trade_time": _today + "-13:30:12", "side": "B", "symbol": "ORCA B", "price": "242.75", "size": "4", "commission": "1.0"}]
    fake.pos_rows = fake.pos_rows + [{"ticker": "ORCA B", "position": "4", "avgCost": "243.0", "mktPrice": "245.9", "unrealizedPnl": "11.6"}]
    v2 = b.view()
    chk("view() speaks our tickers: IBKR's 'ORCA B' on an order row, an execution and a position reads ORCA-B everywhere (the verdict matches it to the ledger)",
        [o["ticker"] for o in v2["orders"] if o["coid"] == _bc] == ["ORCA-B"] and [f["ticker"] for f in v2["fills"] if f["id"] == "e4"] == ["ORCA-B"] and "ORCA-B" in v2["positions"] and "ORCA B" not in v2["positions"] and v2["positions"]["ORCA-B"]["qty"] == 4, str(v2["positions"])[:200])
    fake.orders_rows, fake.trade_rows, fake.pos_rows = fake.orders_rows[:-1], fake.trade_rows[:-1], fake.pos_rows[:-1]   # the share-class rows leave: the cases below read the account as it was
    ex = b.executions(3)
    chk("executions(): every listed execution as a plain fact, reported or not, with its fee and its day", [(e["id"], e["t"], e["fee"]) for e in ex] == [("e1", "2026-09-24", 3.2), ("e2", "2026-09-24", 3.2), ("e3", _today[:4] + "-" + _today[4:6] + "-" + _today[6:8], 3.2)], str(ex)[:200])
    chk("view() is a pure read: the executions it shows are not marked seen (settle's job)", b.mem["seen"] == seen_before and "e3" not in b.mem["seen"])
    mem_before = store.read_text(encoding="utf-8")
    q = b.quote(["ACME", "NOPE"])
    chk("quote(): the last price per name from the snapshot (asked twice - the first primes; a C prefix is the closing price), None for a name IBKR does not know, the memory file untouched",
        q == {"ACME": 53.5, "NOPE": None} and fake.snap_calls == 2 and store.read_text(encoding="utf-8") == mem_before, str(q))
    fake2 = _FakeClient(); st_a = Path(scratch.folder(prefix="orchard-ibkr-")) / "a.json"; st_b = st_a.parent / "b.json"
    ba = Ibkr(mode="ibkr-paper", clock=_SAT, client=fake2, store=st_a, book="alpha"); bb = Ibkr(mode="ibkr-paper", clock=_SAT, client=fake2, store=st_b, book="beta")
    ba.client(); bb.client()
    ba.place("2026-09-28", [Order(ticker="ACME", side="BUY", type="STP", level=50.0, qty=10, why="turn", coid="alpha_ACME_20260928_turn")], "20260101-16:00:00")
    bb.place("2026-09-28", [Order(ticker="ACME", side="BUY", type="STP", level=51.0, qty=20, why="turn", coid="beta_ACME_20260928_turn")], "20260101-16:00:00")
    fake2.trade_rows = [{"execution_id": "x1", "order_ref": "alpha_ACME_20260928_turn", "trade_time": "20260928-14:00:00", "side": "B", "symbol": "ACME", "price": "50.0", "size": "10", "commission": "1"},
                        {"execution_id": "x2", "order_ref": "beta_ACME_20260928_turn", "trade_time": "20260928-14:00:01", "side": "B", "symbol": "ACME", "price": "51.0", "size": "20", "commission": "1"}]
    chk("two books on one account: each sees only its own resting orders, executions and view rows (by the client id's book name)",
        [o.coid for o in ba.resting()] == ["alpha_ACME_20260928_turn"] and [o.coid for o in bb.resting()] == ["beta_ACME_20260928_turn"]
        and [f.coid for f in ba.settle("2026-09-28")] == ["alpha_ACME_20260928_turn"] and [f.coid for f in bb.settle("2026-09-28")] == ["beta_ACME_20260928_turn"]
        and [e["id"] for e in ba.executions()] == ["x1"] and [o["coid"] for o in bb.view()["orders"]] == ["beta_ACME_20260928_turn"])
    chk("each book's memory is its own file", st_a.exists() and st_b.exists() and ba.mem["seen"] == ["x1"] and bb.mem["seen"] == ["x2"])
    fake2.trade_rows = fake2.trade_rows + [                                                     # IBKR lists the sell first: the fills come out in the order they happened
        {"execution_id": "x3", "order_ref": "alpha_ACME_20260928_turn_c0_trail", "trade_time": "20260928-14:00:09", "side": "S", "symbol": "ACME", "price": "49.0", "size": "10", "commission": "1"},
        {"execution_id": "x4", "order_ref": "alpha_BOLT_20260928_turn", "trade_time": "20260928-14:00:03", "side": "B", "symbol": "BOLT", "price": "85.0", "size": "10", "commission": "1"},
        {"execution_id": "x5", "order_ref": "alpha_BOLT_20260928_turn_c0_trail", "trade_time": "20260928-14:00:07", "side": "S", "symbol": "BOLT", "price": "84.0", "size": "10", "commission": "1"}]
    f3 = ba.settle("2026-09-28")
    fake2.orders_rows.append({"orderId": 777, "order_ref": "alpha_ACME_20260924a6_reentry_c0_trail", "ticker": "ACME", "side": "SELL", "orderType": "Stop", "price": 50.72, "remainingQuantity": 10, "status": "PreSubmitted"})
    ba.cancel_orders(["alpha_ACME_20260924a6_reentry_c0_trail", "alpha_ACME_never_there"])
    chk("cancel by client id: the named live order is cancelled, one that is not there is no error, the other orders stay", "777" in fake2.cancelled and not any(str(r["orderId"]) == "777" for r in fake2.orders_rows) and any(r["order_ref"] == "alpha_ACME_20260928_turn" for r in fake2.orders_rows), str(fake2.cancelled))
    chk("a market order is placed as MKT for the day, no children", (lambda rq: rq[0].order_type == "MKT" and rq[0].tif == "DAY" and len(rq) == 1)(ba._requests(Order(ticker="ACME", side="BUY", type="MKT", level=None, qty=640, why="flatten", coid="account_ACME_20260928_flatten"))))
    chk("the executions list carries each execution's time", all(e.get("at", "").startswith("20260928-") for e in ba.executions()) and len(ba.executions()) >= 1, str([e.get("at") for e in ba.executions()]))
    chk("executions come out in the order they happened, whatever order IBKR lists them, and each carries its time",
        [(f.ticker, f.side, f.at) for f in f3] == [("BOLT", "BUY", "20260928-14:00:03"), ("BOLT", "SELL", "20260928-14:00:07"), ("ACME", "SELL", "20260928-14:00:09")], str([(f.ticker, f.side, f.at) for f in f3]))
    chk("view() carries the account's values as IBKR marks them (an empty amount is None)", v["values"] == {"net_liq": 100207.5, "cash": -32.1, "unrealized": 59.13, "realized": None}, str(v["values"]))
    # THE CLIENT FOLLOWS THE SESSION (2026-09-29)
    made = []; sess = {"g": 1, "ok": True}

    def fact():
        return {"up": sess["ok"], "authenticated": sess["ok"], "connected": True, "generation": sess["g"], "phase": "authenticated" if sess["ok"] else "lost", "since": "t", "logins": 1, "age_s": 1}

    def factory(port):
        made.append(_FakeClient()); return made[-1]
    bs = Ibkr(mode="ibkr-paper", clock=_SAT, store=Path(scratch.folder(prefix="orchard-ibkr-")) / "s.json", factory=factory, session=fact)
    c1 = bs.client(); c1b = bs.client()
    chk("a client is built from the session's generation and kept while it stands; the account is read; no keep-alive thread is started", len(made) == 1 and c1 is c1b and bs.account == "DU1234567" and not getattr(c1, "tickled", False))
    sess["g"] = 2; c2 = bs.client()
    chk("the generation moved: a new client, the account read again", len(made) == 2 and c2 is not c1 and bs.account == "DU1234567")
    sess["ok"] = False
    try:
        bs.client(); raised = None
    except BrokerDidNotAnswer as ex:
        raised = str(ex)
    chk("the session not ready: the broker did not answer, with the owner's words, nothing built", raised and "lost" in raised and len(made) == 2, raised)
    # THE ACCOUNTS CALL IS THE CLIENT'S (2026-11-07, the books in trouble at 15:10:12): the gateway at the wire - IBKR's own client
    # code above it, its HTTP answers as the gateway gave them - whose brokerage session is made new under the client
    import requests as _rq

    class _Wire:
        def __init__(self):
            self.made, self.asked, self.fail = False, [], {}   # fail: (method, path) -> what the wire does instead of answering - "timeout", "refused", or an HTTP status

        def restart(self):
            self.made = False                            # a new brokerage session, the status authenticated throughout: the owner's generation does not move

        def request(self, method, url, **k):
            path = url.split("/v1/api/", 1)[1]
            self.asked.append(path)
            r = _rq.models.Response()
            r.url, r.status_code, r.reason, r._content = url, 200, "OK", b"[]"
            how = self.fail.get((method, path))
            if how == "timeout":
                raise _rq.exceptions.ReadTimeout("HTTPSConnectionPool(host='127.0.0.1', port=5000): Read timed out. (read timeout=10)")
            if how == "refused":
                raise _rq.exceptions.ConnectionError("HTTPSConnectionPool(host='127.0.0.1', port=5000): Max retries exceeded (Caused by NewConnectionError: [WinError 10061] No connection could be made because the target machine actively refused it)")
            if how is not None:
                r.status_code, r.reason, r._content = how, {400: "Bad Request", 401: "Unauthorized", 404: "Not Found", 500: "Internal Server Error", 503: "Service Unavailable"}[how], b'{"error":"the wire\'s answer"}'
                return r
            if path == "iserver/accounts":
                self.made = True
                r._content = b'{"accounts": ["DU1234567"], "selectedAccount": "DU1234567"}'
            elif path.startswith("iserver/") and not self.made:
                r.status_code, r.reason, r._content = 500, "Internal Server Error", b'{"error":"Please query /accounts first"}'
            elif path.startswith("iserver/account/") and path.endswith("/summary"):
                r._content = b'{"netLiquidationValue": 100000}'
            elif path == "iserver/account/orders":
                r._content = b'{"orders": []}'
            return r

        def close(self):
            pass

    wires = []

    def wired(port):
        c = _gateway_client(port)
        c._session = _Wire()
        wires.append(c._session)
        return c
    gen = {"g": 1}
    fact3 = lambda: {"up": True, "authenticated": True, "connected": True, "generation": gen["g"], "phase": "authenticated", "since": "t", "logins": 1, "age_s": 1}
    bw3 = Ibkr(mode="ibkr-paper", clock=_SAT, store=Path(scratch.folder(prefix="orchard-ibkr-")) / "w3.json", factory=wired, session=fact3, book="alpha")
    got1 = bw3.settle("2026-11-06"); w3 = wires[-1]; n1 = len(w3.asked)
    bw3.positions(); bw3.settle("2026-11-06")
    chk("a session's first iserver read is preceded by the client's own accounts call, made once in it; the account is the session's; a portfolio read asks nothing of it",
        got1 == [] and w3.asked[0] == "iserver/accounts" and w3.asked.count("iserver/accounts") == 1 and bw3.account == "DU1234567" and not any(a.startswith("iserver/accounts") for a in w3.asked[n1:]), w3.asked)
    w3.restart()
    try:
        bw3.settle("2026-11-06"); said3 = None
    except Exception as ex:
        said3 = ex
    n2 = len(w3.asked); got3 = bw3.settle("2026-11-06")
    chk("the brokerage session made new under the client (the owner's generation unmoved): the read the gateway refuses is the broker not answering - the round waits, never trouble - and the next read makes the accounts call first in the session that stands",
        said3 is not None and isinstance(said3, BrokerDidNotAnswer) and "accounts call again" in str(said3) and got3 == [] and w3.asked[n2:][:1] == ["iserver/accounts"] and len(wires) == 1, (repr(said3), w3.asked[n2:]))
    gen["g"] = 2; bw3.settle("2026-11-06")
    chk("a new generation: a new client, its first iserver read again preceded by its accounts call", len(wires) == 2 and wires[-1].asked[0] == "iserver/accounts" and wires[-1].asked.count("iserver/accounts") == 1, wires[-1].asked)
    cv = wired({"port": 5000}); wv = wires[-1]
    view1 = (cv.live_orders().data, cv.trades(days="7").data, cv.account_summary("DU1234567").data)
    wv.restart()
    try:
        cv.account_summary("DU1234567"); saidv = None
    except Exception as ex:
        saidv = ex
    nv = len(wv.asked); view2 = cv.account_summary("DU1234567").data
    chk("the app server's account view needs no accounts call of its own: its orders, trades and summary answer in a fresh session, and after the session is made new the summary answers once the refused read has said so",
        view1[2] == {"netLiquidationValue": 100000} and wv.asked[0] == "iserver/accounts" and isinstance(saidv, BrokerDidNotAnswer) and view2 == {"netLiquidationValue": 100000} and wv.asked[nv:][:1] == ["iserver/accounts"], (wv.asked, repr(saidv)))
    # THE BROKER DID NOT ANSWER IS NAMED IN THE CLIENT (the 2026-12-13 alerts: a read that timed out, then answered 500 and 503, was filed with
    # Orchard's own defects): the gateway at the wire, IBKR's own client code above it (its retries off: the shape after them is the same),
    # each request met once with each way of not answering, and the answers that are answers
    cs = wired({"port": 5000}); ws = wires[-1]; cs._max_retries = 0
    cs.accounts()
    trades, orders, order1 = "iserver/account/trades", "iserver/account/DU1234567/orders", "iserver/account/DU1234567/order/7"

    def met(method, path, how):
        ws.fail = {(method, path): how}
        try:
            cs.request(method, path)
            return None
        except Exception as ex:
            return ex
        finally:
            ws.fail = {}
    shapes = {("GET", "timeout"): met("GET", trades, "timeout"), ("GET", "refused"): met("GET", trades, "refused"), ("GET", 500): met("GET", trades, 500),
              ("GET", 503): met("GET", trades, 503), ("GET", 401): met("GET", trades, 401), ("GET", 400): met("GET", trades, 400), ("GET", 404): met("GET", trades, 404),
              ("POST", "timeout"): met("POST", orders, "timeout"), ("POST", "refused"): met("POST", orders, "refused"), ("POST", 500): met("POST", orders, 500),
              ("POST", 503): met("POST", orders, 503), ("POST", 401): met("POST", orders, 401), ("DELETE", 503): met("DELETE", order1, 503), ("DELETE", "timeout"): met("DELETE", order1, "timeout")}
    named = {k: (type(v).__name__ if v is not None else None) for k, v in shapes.items()}
    chk("A QUESTION NOT ANSWERED IS THE BROKER NOT ANSWERING: a read that times out (ibind's TimeoutError after its retries), finds no connection, is answered 500 or 503, or finds the session gone (401) - each BrokerDidNotAnswer, saying what was asked and the broker's own words",
        all(named[("GET", h)] == "BrokerDidNotAnswer" for h in ("timeout", "refused", 500, 503, 401))
        and all(("GET %s" % trades) in str(shapes[("GET", h)]) for h in ("timeout", "refused", 500, 503, 401))
        and "no reply in time" in str(shapes[("GET", "timeout")]) and "Reached max retries" in str(shapes[("GET", "timeout")]) and "no connection" in str(shapes[("GET", "refused")])
        and ":: 500 ::" in str(shapes[("GET", 500)]) and ":: 503 ::" in str(shapes[("GET", 503)]) and "401" in str(shapes[("GET", 401)]), named)
    chk("AN ANSWER IS AN ANSWER: a read refused with 400 or 404 is raised as IBKR's own error, never the broker not answering",
        named[("GET", 400)] == "ExternalBrokerError" and named[("GET", 404)] == "ExternalBrokerError", named)
    chk("A WRITE NOT ANSWERED STAYS AS LOUD AS IT WAS: an order placed or cancelled that times out, finds no connection, or is answered 500 / 503 is raised as ibind raised it (the broker may have taken it); a write the session refused (401) never reached the broker - the broker not answering, as before",
        named[("POST", "timeout")] == "TimeoutError" and named[("POST", "refused")] == "ExternalBrokerError" and named[("POST", 500)] == "ExternalBrokerError" and named[("POST", 503)] == "ExternalBrokerError"
        and named[("DELETE", 503)] == "ExternalBrokerError" and named[("DELETE", "timeout")] == "TimeoutError" and named[("POST", 401)] == "BrokerDidNotAnswer", named)
    ws.restart()
    try:
        cs.request("POST", orders); acc_w = None
    except Exception as ex:
        acc_w = ex
    ws.fail = {("GET", "iserver/accounts"): 503}
    try:
        cs.request("POST", orders); acc_q = None
    except Exception as ex:
        acc_q = ex
    ws.fail = {}
    chk("a write in a brokerage session made new under the client: the gateway's accounts-first refusal is the broker not answering (it never took the order); the next write first asks the accounts call, and that call unanswered (503) is the broker not answering - the write never sent",
        isinstance(acc_w, BrokerDidNotAnswer) and "accounts call again" in str(acc_w) and isinstance(acc_q, BrokerDidNotAnswer) and "GET iserver/accounts" in str(acc_q) and ws.asked[-1] == "iserver/accounts", (repr(acc_w), repr(acc_q), ws.asked[-3:]))
    # THE CANCEL FOR A BOOK WHOSE NAME CARRIES AN UNDERSCORE (2026-09-29, the double sell's cause)
    fake4 = _FakeClient(); bu = Ibkr(mode="ibkr-paper", clock=_SAT, client=fake4, store=Path(scratch.folder(prefix="orchard-ibkr-")) / "u.json", book="gamma_book"); bu.client()
    bu.place("2026-09-24", [Order(ticker="ACME", side="BUY", type="STP", level=52.15, qty=640, why="re-entry", coid="gamma_book_ACME_20260924_reentry",
                                  children=[{"side": "SELL", "type": "STP", "level": 50.72, "pct": None, "floor": None, "why": "trail", "qty": 640}])], "20260101-16:00:00")
    fake4.orders_rows = [{"orderId": 91, "order_ref": "gamma_book_ACME_20260924_reentry", "ticker": "ACME", "side": "BUY", "orderType": "STP", "price": "52.15", "totalSize": "640", "filledQuantity": "640", "status": "Filled"},
                         {"orderId": 92, "order_ref": "gamma_book_ACME_20260924_reentry_c0_trail", "parentId": 91, "ticker": "ACME", "side": "SELL", "orderType": "STP", "price": "50.72", "remainingQuantity": "640", "status": "PreSubmitted"}]
    n4 = len(fake4.cancelled); fake4.placed = []
    bu.place("2026-09-25", [Order(ticker="ACME", side="SELL", type="TRAIL", level=52.24, qty=640, why="trail", pct=0.0094, coid="gamma_book_ACME_20260925_trail")], "20260101-16:00:00")
    chk("a book named with an underscore: placing the next set first cancels the name's resting exit at IBKR (matched by the row's ticker, not a parse of the client id) - the old child is gone before the new pair rests",
        "92" in {str(x) for x in fake4.cancelled} and len(fake4.cancelled) - n4 == 1 and len(fake4.placed) == 1, "cancelled %s placed %d" % (fake4.cancelled[n4:], len(fake4.placed)))
    fake.orders_rows = [{"orderId": 9, "order_ref": "b_DYNA_20260928_reentry_c0_trail", "ticker": "DYNA", "side": "SELL", "orderType": "Stop", "price": "", "stop_price": "172.40", "totalSize": "4", "remainingQuantity": "4", "filledQuantity": "0", "status": "PreSubmitted", "parentId": 8}]
    rs = b.resting()
    chk("a child stop after its parent filled: the Web API leaves price empty and puts the trigger in stop_price - resting() reads it there (the reconcile saw no level and could not move DYNA's stop from 172.40 to 198.33)", len(rs) == 1 and rs[0].level == 172.4 and rs[0].coid == "b_DYNA_20260928_reentry_c0_trail", str([(o.coid, o.level) for o in rs]))
    # STAGED NEXT-OPEN ORDERS (2026-10-03): in the session and in the minutes after the close a set holding a market-on-open is staged -
    # nothing at IBKR touched; from 5 minutes after the close it goes out; IBKR's in-session refusal is read as not yet
    cal_s = XT.Calendar.xnys()
    chk("IBKR's window for a next-open order: yes at 09:29 Friday (before the open); not at 11:00, 15:59, 16:00, 16:04; yes at 16:05, Saturday noon, Sunday",
        opg_open(XT.et("2026-10-02", "09:29"), cal_s) and not opg_open(XT.et("2026-10-02", "11:00"), cal_s) and not opg_open(XT.et("2026-10-02", "15:59"), cal_s)
        and not opg_open(XT.et("2026-10-02", "16:00"), cal_s) and not opg_open(XT.et("2026-10-02", "16:04"), cal_s) and opg_open(XT.et("2026-10-02", "16:05"), cal_s)
        and opg_open(XT.et("2026-10-03", "12:00"), cal_s) and opg_open(XT.et("2026-10-04", "20:00"), cal_s))
    now_s = [XT.et("2026-10-02", "11:00")]
    fake_s = _FakeClient()
    bst = Ibkr(mode="ibkr-paper", client=fake_s, store=Path(scratch.folder(prefix="orchard-ibkr-")) / "st.json", clock=lambda: now_s[0])
    moo_s = Order(ticker="ACME", side="BUY", type="MOO", level=None, qty=8, why="follow", coid="alpha_ACME_20261001_follow")
    staged = []
    for hhmm in ("11:00", "16:03"):
        now_s[0] = XT.et("2026-10-02", hhmm)
        try:
            bst.place("2026-10-02", [moo_s], "20261002-%s:00" % hhmm); staged.append(False)
        except NotAcceptedYet:
            staged.append(True)
    untouched = not fake_s.placed and not fake_s.cancelled
    now_s[0] = XT.et("2026-10-02", "16:06")
    bst.place("2026-10-02", [moo_s], "20261002-16:06:00")
    chk("a set holding a market-on-open is STAGED at 11:00 and 16:03 (not accepted yet, nothing at IBKR cancelled or placed) and goes out at 16:06",
        staged == [True, True] and untouched and len(fake_s.placed) == 1, str((staged, untouched, len(fake_s.placed))))
    class _InSession(_FakeClient):
        def place_order(self, reqs, answers, account_id=None): return self._R({"error": "BUY 8 ACME NYSEARCA\nAt the open order can not be executed."})
    bis = Ibkr(mode="ibkr-paper", client=_InSession(), store=Path(scratch.folder(prefix="orchard-ibkr-")) / "is.json", clock=_SAT)
    bis.client()
    try:
        bis.place("2026-10-02", [moo_s], "20261003-12:00:00"); got_is = None
    except Exception as ex:
        got_is = type(ex).__name__
    chk("the backstop: IBKR's \"At the open order can not be executed\" on a next-open order is not accepted yet, never a halt", got_is == "NotAcceptedYet", got_is)
    # NOT ACCEPTED YET (2026-10-02, the 2026-09-30 halt): IBKR answers next-open orders sent just after the close with "Exchange is closed"
    class _Closed(_FakeClient):
        def place_order(self, reqs, answers, account_id=None): return self._R({"error": "SELL 4 COG NASDAQ.NMS\nExchange is closed."})
    bc = Ibkr(mode="ibkr-paper", clock=_SAT, client=_Closed(), store=Path(scratch.folder(prefix="orchard-ibkr-")) / "mem.json")
    bc.client()
    got = []
    for od in (Order(ticker="ACME", side="SELL", type="MOO", level=None, qty=120, why="follow", coid="x_ACME_20260930_follow"),
               Order(ticker="ACME", side="SELL", type="MKT", level=None, qty=120, why="flatten", coid="x_ACME_20260930_flatten")):
        try:
            bc.place("2026-09-30", [od], "20260101-16:00:00")
            got.append(None)
        except Exception as ex:
            got.append((type(ex).__name__, str(ex)[:60]))
    chk("\"Exchange is closed\" on a next-open order (MKT OPG) is NOT ACCEPTED YET - the reconcile places it again; on a same-day market order it is a refusal (the book halts)",
        got[0] is not None and got[0][0] == "NotAcceptedYet" and got[1] is not None and got[1][0] == "RuntimeError" and got[1][1].startswith("IBKR refused the order"), str(got))
    print("RESULT:", "ALL PASS" if ok else "FAILURES")
    return ok


if __name__ == "__main__":
    sys.exit(0 if _selftest() else 1)
