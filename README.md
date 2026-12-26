# Orchard

Orchard is software for studying the US stock market and testing trading ideas on its past. You use it in a web browser: look at
any stock or at the whole market, write a rule for when to buy and when to sell, see how that rule would have done, and then let it
trade with pretend money. It runs on one Windows computer, as a Python server and one web page.

![The app's page: the S&P 500 as boxes grouped by sector, below it the same stocks as circles, and on the right one stock's chart](docs/media/overview.png)

*The S&P 500 two ways - by sector, each box sized by the company's market value, and as circles of stocks that moved together, both
coloured by return over 21 trading days - beside one stock's chart with two moving averages, its volume and its RSI.*

The pictures on this page are made by [`app/tour.py`](app/tour.py), which works the app's own page on a frozen copy of the data; in the
moving ones the waits are cut and the mouse pointer is drawn in, and a line under the map's film says what is asked and what is set.

## What you can do with it

- **Look at any US-listed stock's chart**, with indicators drawn over its prices.
- **See the whole market as a map**: the S&P 500, or the funds that follow its sectors, as boxes sized and coloured by a measure you
  choose over a stretch of time you choose, grouped by sector, by rank or by which stocks tend to move together. The index's
  members are the ones it had on the date you look at, not today's.

  ![A film of the S&P 500's boxes in four parts: by sector, red and then green, one candle at a time; the same boxes over longer stretches; then in groups that moved together, those with the highest beta on the left; then one box a group, from February to August 2020](docs/media/map.gif)

  *Four questions, each asked with the page's own controls. What did the market do, one candle at a time, in April 2025? And over 5, 21
  and 252 candles? Which groups of stocks moved, and was it the risky ones? Here the groups are the stocks that moved together, and beta
  says how strongly a stock moves with the market (the fund SPY). Last: with the groups fixed on 19 February 2020, how did each fare
  until the end of August? There each box is a whole group, named by one of its stocks.*

  The measure need not set a box's size. It can also only put the boxes in order, all the same size, largest value first from the left,
  as in the film's third part.

- **See which stocks move together.** The market is drawn as circles inside circles: the closer two stocks' returns have followed
  each other, the further in the circle that holds them both. Turn the wheel to go in; click a circle to chart it as a group, or a name
  to chart the stock.

  ![Zooming into the market's circles until one group fills the pane, then its members' lines on the chart, then one member's candles](docs/media/clusters.gif)

  *Into one group of the S&P 500, then its members' lines on the chart with their average in white, then one of them alone.*

- **Write a rule** for when to buy and when to sell, in a small language of its own (the next section). Rules are made, read,
  changed and saved in the app; none is built into the code.
- **Test a rule on the past** and see its account value over time, its worst falls and every trade it made.

  ![A finished test: a trade marked on the stock's chart, and beside it the account value, each month's result and the list of trades](docs/media/test.png)

  *A rule tested on one stock from 2018: a trade on the chart, sold in parts, the account value against holding the stock, and each
  month's result.*

- **Let a rule trade on paper**: a separate process trades it with pretend money, against Orchard's own simulated broker or, if you
  connect one, an Interactive Brokers paper account.
- **Read a company's quarterly figures**, taken from its filings with the SEC.

  ![Bars for twelve quarters of one company, with a dashed line for its net income](docs/media/figures.png)

  *Twelve quarters of one company: what its net income, the dashed line, is made of.*

## The rule language

A rule says when to buy and when to sell, in a small language whose few words combine. You do not type code: in the app's editor you
pick an indicator on the chart, a word it offers and what to compare it with, and each line reads as a sentence.

A rule is **buy** lines and **sell** lines, any one of which can act. A line has at most one **when**, the moment to act, and any
number of **while** conditions that must all hold then, each of which can be turned around with **not**. It says what it does (buy,
sell all, or sell a share) and at what price.

Three rules invented for this page, in the code's own words (a *candle* is one bar of a price chart, of any length):

```
buy    buys, at the next open
       when SMA 20 crosses above SMA 50
sell   sells all that remains, at the next open
       when SMA 20 crosses below SMA 50
```

Buys when the 20-candle simple moving average (SMA) crosses above the 50-candle one; sells all when it crosses back.

```
buy    buys, at the next open
       when SMA 20 crosses above SMA 50
       while close is above SMA 200
       while not RSI 14 is above 70
sell   sells all that remains, at the next open
       when SMA 20 crosses below SMA 50
sell   sells 50% of what is held, at the next open
       when close crosses above position entry + 3 × ATR 14
```

The same, only while the close is above the 200-candle SMA and the RSI 14 (a 0-100 gauge of recent gains against losses) is not above
70; it sells half when the close crosses above the entry price plus three ATR 14 (the average range of the last 14 candles).

![The rule built line by line in the editor above a stock's chart, then its test beside the chart](docs/media/rule.gif)

*This rule made in the editor on one stock's chart, and then its test.*

```
over   S&P 500, up to 10 names at once
buy    buys, at the next open
       when rank in S&P 500 by return 60 enters the top 10
sell   sells all that remains, at the next open
       when rank in S&P 500 by return 60 leaves the top 20
```

Over the S&P 500's members of each day, ranked by their return over 60 candles: buys one entering the top 10, sells it on leaving the
top 20, up to 10 held at once.

![The third rule's test: one of the stocks it traded with the trades marked, and beside it the account value, the worst falls and the list of trades](docs/media/universe.png)

*This rule's test from 2018: a stock it traded in the last year, its account value against the fund SPY, its worst falls and its latest
trades.*

No rule names a stock: it runs on the chart's stock or over a set of stocks. The editor offers only what each indicator can say, and a
rule that compares unlike things or reads a candle not yet closed is refused, with the reason. Saved rules over a set of stocks can
run together, each with a share of the money. The language is in [`library/rules.py`](library/rules.py), its engine in
[`library/rule_strategy.py`](library/rule_strategy.py).

## What you need

- Windows, git and Python 3.13 (64-bit).
- A paid Polygon.io stocks plan: every price comes from Polygon.io, and Orchard asks it for the market's history from 2018 without a
  limit on the number of requests. The manual says what the code asks of the plan.
- A name and an e-mail address: the SEC asks every program that reads its filings to say who is asking.
- Time and disk space: the first start downloads the whole market's history, which takes a long time and a lot of disk.
- Optional: an Interactive Brokers account, for paper trading at a real broker and for seeing your own account in the app. The
  manual says which of its uses place real orders.

## Start it

1. Clone this repository.
2. Copy `.env.example` to `.env` and fill in its two lines: your Polygon.io key, and your name and e-mail address for the SEC.
3. Double-click `app\launch.bat`. The first time, it installs what Orchard needs and starts the download.
4. Open http://localhost:8770/, the app.

A second address, http://localhost:8700/, is the status page of the process that starts all of Orchard's parts and keeps them
running: whether each one is up, its log, and any alerts.

The full manual, with what Orchard keeps on your computer and where, is [docs/install.md](docs/install.md). Every setting is
described in [docs/settings.md](docs/settings.md).

## Where things are in the code

| Folder | What is in it |
|---|---|
| [`app/`](app) | The programs that run: the server ([`serve.py`](app/serve.py)), the page ([`index.html`](app/index.html)), the paper trader ([`trader.py`](app/trader.py)), the data download ([`refresh.py`](app/refresh.py)), the process that starts and watches the others ([`supervisor.py`](app/supervisor.py)) and the starter ([`launch.bat`](app/launch.bat)). |
| [`library/`](library) | What the programs compute with: the data, the candles, the indicators, the rule language, the backtest and the paper trading. `app/` uses `library/`; `library/` never uses `app/`. |
| [`library/brokers/`](library/brokers) | The simulated broker and Interactive Brokers, behind one interface. |
| [`library/data/`](library/data) | Facts kept by hand because no source gives them, such as how S&P 500 members continued under new records. |
| [`docs/`](docs) | The install manual and the settings. |

## What is hard here, and what Orchard does about it

- **A test of the past must not see the future.** A rule reads prices only through one function that refuses anything not yet known
  at the moment being tested ([`library/timeline.py`](library/timeline.py)). The test runs a rule step by step and fills its orders
  only on prices that come after they were placed ([`library/simulate.py`](library/simulate.py)). Checks run calculations on the data
  cut short and on the full data, and require the two to agree up to the cut.
- **Tickers change hands, companies leave the market, and the index changes its members.** A ticker can belong to one company and
  later to another, so prices are kept per security under a permanent id, and who held a ticker on a date is asked of the price vendor
  ([`library/identity.py`](library/identity.py)). The S&P 500's members are worked out for each date from the public tables of its
  members and changes ([`library/sp500_universe.py`](library/sp500_universe.py)). A test of the past then trades the stocks that existed then, not only
  today's survivors.
- **The price vendor corrects its data after the fact.** Every reply is kept exactly as it was sent, and a later correction is kept
  beside the earlier reply rather than over it ([`library/candles_archive.py`](library/candles_archive.py)). Everything Orchard
  prepares is built from those replies on the computer and can be rebuilt from them
  ([`library/candle_store.py`](library/candle_store.py)).
- **Prices come in many candle lengths.** Code that handles each length its own way drifts out of step. Orchard prepares every
  length in one format and reads it through one function ([`library/candles.py`](library/candles.py));
  [`app/tripwire.py`](app/tripwire.py) counts each place in the code that still treats a length specially, and refuses a change that
  adds one.
- **A number should be computed in one place.** The server computes everything; the page only draws what it is sent. The page once
  built its own candles in four different ways that disagreed, which is what this replaced.
- **A running program has to change without breaking.** Most modules carry their own self-test, run by running the module. A browser
  suite ([`app/suite.py`](app/suite.py)) drives the real page on a frozen copy of the computer's data. When Orchard is set to update
  itself from a git remote, a pushed change is tested this way before it runs, and the page moves to the new code only once the new code answers
  everything the old code did, on the same address with no gap ([`app/landing.py`](app/landing.py)). How a change is checked:
  [docs/install.md](docs/install.md#checks).

## What kind of project this is

Orchard is one person's research and trading tool, built for and run on one computer. It has no sign-in and is not a product.
Nothing in it is investment advice, and trading through it is at your own risk.

## Rights

© 2026 soh534. All rights reserved. This code is published to be read. No licence is granted to use, copy, modify or distribute it.
