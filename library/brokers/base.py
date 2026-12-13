# -*- coding: utf-8 -*-
"""THE BROKER INTERFACE (the Books foundation, 2026-09-24). The trader speaks only this; the mode picks the adapter.

  place(t, orders, at) the book's resting orders from the moment `at` (the ledger's stamp) - the whole set; whatever rested before
                       for these tickers is replaced (the trader re-derives every order every close, so a broker holds exactly the
                       set placed last). A real broker places them now (`at` is the record of it); the sim from that moment
  settle(t)            exchange date t: what filled. The sim carries its books by the matcher as far as the data reaches on that day;
                       a real broker asks the broker what filled
  fills(t)             what the broker reports filled on exchange date t - the RECORD; never what was sent
  positions()          what the broker says is held: ticker -> (qty, avg price)
  resting()            the orders still on the book
  cancel(tickers)      every resting order for these names is gone (a removed book, a name leaving the list)

Verify, don't assume (the Garden rule): the trader reconciles its ledger against positions() every cycle and halts the book on
a disagreement."""


class NotAcceptedYet(Exception):
    """The broker does not take this order at this moment but will shortly - IBKR answers next-open orders sent in the minutes just
    after the close with "Exchange is closed" and takes the same orders a few minutes later (2026-09-28..30: refused at 16:03-16:04
    ET, taken at 16:06-16:08). Not a failure: the orders stand in the book's ledger and the reconcile places them again next round."""


class BrokerDidNotAnswer(Exception):
    """THE BROKER DID NOT ANSWER, AND ASKING CHANGED NOTHING AT IT: a question (a read) that got no reply in time, no connection, or a
    5xx; or any request the session refused before the broker took it (the session gone, or not ready to be asked). Named by the adapter's
    one client where the answer is born, with the broker's own words and what was asked. The round waits and asks again: nothing at the
    broker is unknown. A write whose answer did not come is never this - the broker may have taken it - and stays what it was."""


class Broker:
    mode = "base"

    def place(self, t, orders, at):
        raise NotImplementedError

    def settle(self, t):
        raise NotImplementedError

    def fills(self, t):
        raise NotImplementedError

    def positions(self):
        raise NotImplementedError

    def resting(self):
        raise NotImplementedError

    def cancel(self, tickers):
        raise NotImplementedError
