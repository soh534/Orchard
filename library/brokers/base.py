# -*- coding: utf-8 -*-
"""THE BROKER INTERFACE (the Books foundation, 2026-09-24). The trader speaks only this; the mode picks the adapter.

  place(t, orders)     the book's resting orders for the bar AFTER exchange date t - the whole set; whatever rested before for
                       these tickers is replaced (the trader re-derives every order every close, so a broker holds exactly the
                       set placed last)
  settle(t, bar_of)    exchange date t has a bar: fill what the bar reached. The sim fills by the model's rule; a real broker
                       ignores bar_of and asks the broker what filled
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


class Broker:
    mode = "base"

    def place(self, t, orders):
        raise NotImplementedError

    def settle(self, t, bar_of):
        raise NotImplementedError

    def fills(self, t):
        raise NotImplementedError

    def positions(self):
        raise NotImplementedError

    def resting(self):
        raise NotImplementedError

    def cancel(self, tickers):
        raise NotImplementedError
