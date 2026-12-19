# Installing and running Orchard

This manual takes a fresh Windows computer to Orchard answering in a browser, and says what Orchard keeps and where.
What Orchard is: [the README](../README.md). Every setting: [settings.md](settings.md).

Orchard is a personal research and trading tool. Nothing in it is investment advice, and trading through it is at your own risk.

## 1. Before you start

| You need | Why |
|---|---|
| Windows | The starter is a Windows batch file and the supervisor uses the system's own tools. |
| git | To clone the repository; the supervisor and the backup also run git. |
| Python 3.13, 64-bit | The version named in [`.python-version`](../.python-version). Get it from python.org (the Windows installer). The starter looks for it through the `py` launcher, then as `python` on the PATH, and says so if it finds neither. |
| A Polygon.io account and key | Every price comes from Polygon.io. See [the key](#the-price-vendors-key) below. |
| A name and an e-mail address | The SEC asks every program that reads its EDGAR filings to say who is asking. |
| Disk space and time | The packages take about 900 MB. The market's history is downloaded on the first launch: it takes a long time and a lot of disk. |

Optional, each installed or asked for only when it is used:

- An NVIDIA card: the first launch then also installs the CUDA build of torch (about 2.5 GB).
- A broker connection (Interactive Brokers): see [the broker](#5-the-broker-optional). It needs Java, which Orchard installs through winget when the broker part first starts.
- ffmpeg on the PATH: only if you turn on the screen recording (`RECORDING_HOURS` in [settings.md](settings.md)).

## 2. Settings

Copy `.env.example` to `.env` in the same folder (the checkout's top folder) and fill in its two lines:

- `POLYGON_API_KEY`: the key to the price vendor.
- `SEC_CONTACT`: a name and an e-mail address for the SEC.

What each is, what happens without it, and the optional settings, are in [settings.md](settings.md), which is written from the code's
own table. `.env` is never committed (it is in `.gitignore`).

### The price vendor's key

Make a key in your Polygon.io account. What the code asks of the vendor:

- The aggregates: the whole US market one session at a time, and each stock's own range of candles.
- The reference endpoints: tickers, splits, dividends and IPOs.
- History from 2018-01-01, the first moment the store holds.
- The code assumes no cap on the number of requests: it keeps up to 16 asks in flight.
- The feed is taken to run 15 minutes behind the market.

Which of the vendor's plans gives all of this is not stated in the code. Choose a paid stocks plan that covers the history from
2018 and has no request limit.

## 3. The first launch

Double-click `app\launch.bat` (or run it from a terminal in the checkout). Each step, and where it lives:

| Step | What happens | Where |
|---|---|---|
| 1 | The starter makes `.venv`, Orchard's own Python, from the Python 3.13 it finds (about 10 seconds). With no Python 3.13 it says where to get one and waits. | [`app/launch.bat`](../app/launch.bat) |
| 2 | It runs the supervisor, and starts it again whenever it exits to reload its code. The window stays open: it is the supervisor's console. | [`app/launch.bat`](../app/launch.bat) |
| 3 | The supervisor refuses to start if another supervisor already holds its port. | [`app/supervisor.py`](../app/supervisor.py) `run` |
| 4 | It installs the packages at the versions pinned in [`constraints.txt`](../constraints.txt): a few minutes the first time, and nothing after. If the install fails, the start stops and the window says why. Then the optional parts: the CUDA build of torch where an NVIDIA card is, and the browser Playwright drives. | [`app/provision.py`](../app/provision.py) |
| 5 | It starts its children: the app server, the data refresh, the trader, the backup and the maker. The broker's session owner starts only if a broker is set up. | [`app/supervisor.py`](../app/supervisor.py) `default_children` |
| 6 | The data refresh starts its first pass at once: it downloads every session of the whole market since 2018-01-01, each name's reference facts and the companies' filings, then builds the world from them. A pass resumes where the last one stopped. | [`app/refresh.py`](../app/refresh.py), [`library/ingest.py`](../library/ingest.py) |

When the supervisor is up, its console says so, with the address of its status page.

### What answers

| Address | What |
|---|---|
| http://localhost:8770/ | The app. |
| http://localhost:8700/ | The supervisor's status page: each child, its log, the alerts. |

Only this computer can open them. Orchard has no sign-in, so it answers only this computer's own requests: another computer
on your network, or another site's page in your browser, is refused. `APP_ADDRESS` in [settings.md](settings.md) chooses
the address they listen on.

The supervisor does not open a browser: open the app's address yourself.

### While it is not ready

- In the first minutes the app's address may not answer at all: the packages are still installing. The console shows how far it is.
- Once the page opens, the data chip at its top says `first-time setup` while the history is downloaded, then `building the dataset`. Hover over it for the counts. A failure is shown there in red with its reason, and the pass is tried again every five minutes.
- What the app does without each of the two settings is in [settings.md](settings.md).

### Later launches

The same double-click. Nothing is installed again, and the refresh downloads only what is new.

- To start Orchard when you log on: `.venv\Scripts\python.exe app\supervisor.py --install-service` (one Startup shortcut to `app\launch.bat`).
- To stop it: Ctrl-C in its window, or `.venv\Scripts\python.exe app\supervisor.py --stop`.
- Alerts appear on the status page. They are sent by e-mail only after `app\supervisor.py --set-notify`.
- By default the code changes only when you change it. With `UPDATES_FROM` set (see [settings.md](settings.md)), the supervisor follows a git remote and tests each pushed change before it runs it.

## 4. What is yours and where it lives

The checkout's parent folder is called `<parent>` below.

| What | Where | What it holds | Safe to delete? |
|---|---|---|---|
| Settings | `.env` in the checkout ([settings.md](settings.md)) | Your key and contact, and any optional settings. | Yes, but Orchard stops fetching until it is written again. |
| Your saved work | `<parent>\OrchardData`, beside the checkout | Your saved strategies, lines and mixes, the watchlist and the paper books' definitions. | **No.** Nothing can make it again. |
| Price data and everything derived | `.local` in the checkout | The vendor's replies as sent, the store, the world and the kept derivations built from them; the logs; the supervisor's and the books' state. Large. Never synced and never committed. | Partly. See below. |
| The backup | `OrchardBackup` in your home folder | Copies the backup child makes (see below). | Yes, but it is your copy of what cannot be made again. |
| The broker's files | `.local\ibkr` | Only if you connect a broker: see [the broker](#5-the-broker-optional). | Not while a broker is connected. |
| Orchard's own Python | `.venv` in the checkout | The packages. | Yes: the next launch makes it again. |

Inside `.local`:

- `.local\derived` is rebuilt from the vendor's replies and can be deleted while Orchard is stopped. The next launch builds it again, which takes time.
- `.local\candles_archive`, `.local\ingest` and `.local\cache` hold what the vendor and the SEC said. They can be downloaded again, but some of it only as the vendor answers today, and the first download is long.
- `.local\state` holds the paper books' ledgers: every fill that happened, once. **Do not delete it.**
- `.local\logs` holds each process's rolling log and can be deleted.

### The saved work and its backup

`OrchardData` is made the first time you save something in the app. The backup child, which the supervisor runs, makes it a git
repository on its `main` branch at its next pass, commits it every few seconds and pushes it to a bare repository in `OrchardBackup`.
It also copies the paper books' ledgers into it. Its commits are authored as `orchard backup`, so git need not know your name. The
backup commits and copies `main` alone: if `OrchardData` is on another branch, nothing is committed and the status page shows the
backup's alert with the command that puts it back on `main`.

Nothing of the saved work leaves this computer unless `.local\supervisor\backup_settings.json` holds `{"push": true}`; then it is also
pushed to the `origin` remote of `OrchardData`.

## 5. The broker (optional)

Paper books need no broker. A book in the mode `sim` (the page calls it "sim only") is filled by Orchard's own simulated broker from the market's candles.

A book has one of three modes ([`library/books.py`](../library/books.py)). Two of them use Interactive Brokers (IBKR) and place
real orders there ([`library/brokers/ibkr.py`](../library/brokers/ibkr.py), [`app/trader.py`](../app/trader.py)):

| Mode | Where its orders go | With what |
|---|---|---|
| `sim` | Orchard's own simulated broker. No broker, no money. | Nothing. |
| `ibkr-paper` | IBKR's paper account. | The Client Portal Gateway, logged in as the paper user with the paper login's settings. |
| `ibkr-live` | **Your live IBKR account, with real money.** | The live account's Self-Service OAuth keys: settings, with their key files in `.local\ibkr`. |

The trader treats an `ibkr-live` book exactly as it treats an `ibkr-paper` one. The app's page makes only `sim` and `ibkr-paper`
books (the server refuses any other mode there); an `ibkr-live` book exists only if a book's file is written by hand with that mode.

The Portfolio pane shows the live account's positions, open orders, recent trades and summary, read with the same keys; the pane itself
places no order. Nothing in Orchard makes those keys read-only: they are the keys an `ibkr-live` book trades with, and whether they can
trade is decided at IBKR, by the user they are made for. **Any keys you give Orchard can be used by an `ibkr-live` book to trade your
live account.**

Without IBKR, Orchard runs as it does with it, less those parts: the supervisor starts no session owner, sim books run, and what
needs IBKR stays in sight but greyed, saying what is missing - the Portfolio pane's button (hover it), the IBKR paper choice where a
paper book is made, and the row of any IBKR book in the Books pane. A setting given later is seen once Orchard is started again.

How it is set up. What you give IBKR's connection is settings, lines of the same `.env` as every other setting
([`docs/settings.md`](settings.md) says what each is and where it comes from); `.env` is never committed:

| What | How it is given |
|---|---|
| The paper account's login | Two lines: `IBKR_PAPER_USERNAME=...` and `IBKR_PAPER_PASSWORD=...`. Given both, the supervisor starts the session owner, which logs in to the paper account with them; given one, it starts it and its log says which line is missing. |
| The live account's keys | Three lines: `IBKR_LIVE_CONSUMER_KEY=...`, `IBKR_LIVE_ACCESS_TOKEN=...` and `IBKR_LIVE_ACCESS_TOKEN_SECRET=...`, from IBKR's Self-Service OAuth page (and `IBKR_LIVE_REALM=...` if that page names a realm other than `limited_poa`). Their key files, `dh_prime.txt`, `private_encryption.pem` and `private_signature.pem`, go in `.local\ibkr`. The Portfolio pane reads with them, and an `ibkr-live` book trades with them. |
| IBKR's Client Portal Gateway | Downloaded from IBKR into `.local\ibkr` by the session owner on its first start; it needs Java, which it installs through winget if none is found. |
| Logs and the adapter's memory | Written into `.local\ibkr` by the session owner and the trader as they run. |

A line not given, or a login or keys given only in part, is said where you look: the session owner's log and the Books pane for the
paper login, the Portfolio pane's button and the Books pane for the live keys - naming the setting, a key file not there and the
`.env`, never a value.
`app\gateway.py --status` says whether the session is up and whether the login is given. The session owner logs in, keeps the session
alive and logs in again when it ends; nothing else touches the login.

## Checks

How a change is proven here:

1. **A rig.** Most modules test themselves when run as a script, on made-up data in a folder of their own:
   `.venv\Scripts\python.exe library\settings.py`, `.venv\Scripts\python.exe app\provision.py --selftest`. Each ends with a line
   `RESULT: ALL PASS` or the failures. The full list is `GATE_RIGS` in [`app/supervisor.py`](../app/supervisor.py).
2. **The suite.** `.venv\Scripts\python.exe app\suite.py --only "a||b"` starts its own server on a frozen copy of the machine's data
   and drives the real page in a headless browser, running only the steps whose names hold `a` or `b`. It needs the data the first
   launch downloads.
3. **The gate.** With `UPDATES_FROM` set, push to the remote's `candidate` branch or a `queue/<name>` branch. Each commit names the
   suite steps it touches in its last line, `Proves: a || b`, or `Proves: none`. The supervisor runs every rig and those steps on a
   frozen copy of the data, lands the change only if all pass, and runs the whole suite once a night.
