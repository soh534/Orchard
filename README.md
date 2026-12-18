# Orchard

Orchard is a stock market research and trading tool that runs on one Windows computer: a Python server and one web page.
It keeps every reply of a price vendor as it was sent, prepares candles from those replies in one format at every candle size,
and on top of them lets a person look at the US market, write a strategy, test it and trade it on paper.

This is a personal research and trading tool. Nothing in it is investment advice, and trading through it is at your own risk.

## What you do with it

| | |
|---|---|
| Charts | Any US-listed stock at any candle size, with indicators computed on the server. |
| The map | A treemap of the S&P 500 as its members were at each moment (or of the sector funds), each box sized and coloured by a measure over a window you choose, grouped by sector or by clusters of names that move together. |
| Strategies | A small rule language: buy and sell lines made of indicator events (WHEN) and conditions (WHILE). A strategy is made, read, changed and saved in the app; no strategy is built into the code. |
| Backtests | The engine reads prices only through one door that refuses anything not yet known at the moment asked, so a test cannot read the future. A run shows its equity, drawdowns and every trade. |
| Paper books | A saved strategy or mix becomes a book. A separate trader process runs every book each round against a simulated broker, or, if you connect one, a broker's paper account. |
| Fundamentals | Quarterly figures from the companies' SEC EDGAR filings. |
| The supervisor | One process starts and keeps everything else. If you point it at a git remote, it tests each pushed change on a frozen copy of this computer's data and switches the page to the new code only once that code answers everything the old one did, so the page is never interrupted. |

## Start it

You need Windows, git and Python 3.13 (64-bit). Then:

1. Clone this repository.
2. Copy `.env.example` to `.env` and fill in its two lines: a Polygon.io key and your name and e-mail for the SEC.
3. Double-click `app\launch.bat`.
4. Open http://localhost:8770/ (the app) and http://localhost:8700/ (the supervisor's status page).

The first launch installs what it needs and then downloads the market's history, which takes a long time and a lot of disk.
The full manual, including what is yours and where it lives, is [docs/install.md](docs/install.md). Every setting is described in
[docs/settings.md](docs/settings.md).

## How it is built

| Folder | What is in it |
|---|---|
| [`app/`](app) | The processes: the server ([`serve.py`](app/serve.py)), the page ([`index.html`](app/index.html)), the supervisor ([`supervisor.py`](app/supervisor.py)), the trader ([`trader.py`](app/trader.py)), the data refresh ([`refresh.py`](app/refresh.py)), the UI suite ([`suite.py`](app/suite.py)) and the starter ([`launch.bat`](app/launch.bat)). |
| [`library/`](library) | Everything the processes compute with: the data layer, the candles, the world, indicators, the rule language, the engine, the books. `app/` imports `library/`; `library/` never imports `app/`. |
| [`library/brokers/`](library/brokers) | One interface, one adapter per mode: the simulated broker and Interactive Brokers. |
| [`library/data/`](library/data) | Curated facts that are kept in git because no source can give them again, such as the S&P 500's history of members. |
| [`docs/`](docs) | The settings page and the install manual. |

The ideas that help in reading the code:

- **The raw archive, one candle format.** Every candle reply from the vendor is kept as sent ([`candles_archive.py`](library/candles_archive.py)). A prepared store is built from it on this computer, in one format at every size ([`candle_store.py`](library/candle_store.py)), and read through one service ([`candles.py`](library/candles.py)). No code branches on a candle's size; [`app/tripwire.py`](app/tripwire.py) counts what is left.
- **Everything is a moment.** Time is a nanosecond since the epoch. A trading day is the exchange calendar's fact and a label, never the time of something ([`exchange_time.py`](library/exchange_time.py)).
- **A security is its permanent id.** A ticker is a label that securities pass around; prices are keyed by identity, and a ticker is used only at the edges ([`identity.py`](library/identity.py)).
- **The world is a matrix of candles**: names by the slots of one cut, built from the store ([`world.py`](library/world.py)). Every pane is a view on it.
- **The server computes, the page renders.** The page draws what the server sends and computes nothing of its own.
- **The engine's door.** A strategy reads prices only through [`timeline.py`](library/timeline.py), and the orders for a candle come from the state at the previous candle's close.

## How a change is proven

- **Rigs beside the code.** Most modules carry their own test, run as the module: `python library/settings.py`, `python app/provision.py --selftest`. The list of rigs is `GATE_RIGS` in [`app/supervisor.py`](app/supervisor.py).
- **The suite.** [`app/suite.py`](app/suite.py) starts its own server on a frozen copy of the data and drives the real page in a headless browser. `--only "a||b"` runs the steps whose names hold `a` or `b`.
- **The gate.** When the supervisor follows a remote, a pushed commit names the suite steps it touches in a line `Proves: a || b` (or `Proves: none`). The gate runs every rig and those steps before the change lands. The whole suite runs once a night.

More in [docs/install.md](docs/install.md#checks).
