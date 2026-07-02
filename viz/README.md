# Market Explorer

A time-scrubbable, configurable map of the market — a Finviz-style treemap of the
S&P 500 where you drag a slider through history and watch sectors and stocks
heat up and cool down. Built from Polygon daily data — survivorship-free (delisted names included).

## How to open it

**Easiest — double-click `launch.bat`.** It starts a tiny local server (in its
own console window) and opens your browser to the map. **Close the browser tab
and the server exits by itself** a few seconds later — nothing left running.
Closing its console window (or Ctrl-C in it) also stops it.

Or from a terminal: `python viz/serve.py --open`

- Needs **internet** for the d3 [Data-Driven Documents] charting library (CDN); all the
  market data is a **local Polygon cache** on disk.
- On a new trading day, the first open **pulls just that session from Polygon**
  (incremental — seconds) and rebuilds; otherwise it serves the local cache instantly.
  If Polygon can't be reached, it serves the cache and retries on the next new session.

> Opening `index.html` by double-click also works, but then the data only updates
> when *you* rebuild it — the server (`launch.bat` / `serve.py`) is what makes
> every open *and* browser-refresh auto-sync.

## How to use it

**Time** (top-left):
- The **slider** sets the date you're looking at. **◁ / ▷** step it; **▶** animates.
- **step** = how far each ◁/▷ (and each play frame) jumps — 1 day up to 1 year.

**What the colors mean** depends on two controls:
- **window** = the look-back the *return* is measured over, for the **map** (color
  and size). The slider is the *end* date; the window is *how far back*. "6-month
  map ending March 2024" = window `6 months`, slider on March 2024. (A stock can be
  green on 1-month, red on 1-year.) This drives only the map — strategies have their
  own independent **`lookback`** control in the strategy panel.
- **color** dropdown = which metric drives color (green→red). **center 0** anchors
  the scale at zero (green = up, red = down) for signed metrics like return.

**What the box sizes mean:**
- **size** dropdown = which metric drives box area (market cap / return / price).
- **log** = log scale (for big-range positive metrics like market cap, so small
  caps stay visible). Greys out for signed metrics.

**Other:**
- **find** — type a ticker to locate it.
- **legend** — the current color-scale range. Colors are *cross-date comparable*:
  a given shade means the same severity on every date, so scrubbing is meaningful.
- **timeline bands** (the thin strip under the controls) — periods the **S&P 500
  fell ≥10% from a peak** (drawdowns — *not* recessions). Click a band to jump there.
- **hover** any box for its name, sector, and metric values.

## Two insight tricks

- **10-bagger / outlier detector:** turn **center 0 OFF** (and log off). Color then
  uses min-max, so one runaway winner blazes green and forces the rest of the map
  red by comparison — explosive names pop instantly.
- **Catch a breakout starting:** scrub the slider and watch for a single cell
  *breaking away from the pack* into lone-green — that transition is the breakout
  beginning, not after it's done.

## Data & how it's built

The data layer is **`researchv2/polygon_build.py`** — it assembles `data.js` from a
local **Polygon** cache (`researchv2/_polycache/`, downloaded once; no yahoo):
- daily OHLCV per ticker — Polygon aggregates, **including delisted names**,
- name / shares / market cap / sector — Polygon reference,
- point-in-time S&P 500 membership — `data/sp500_changes.csv` via `sp500_universe.py`,
- S&P 500 drawdown episodes for the timeline (computed from SPY, not hardcoded).

It's **survivorship-free**: the universe is every ticker that was an S&P member at any
point in-window (~658, incl. ~155 delisted), and each is **masked to its true membership
window**, so the treemap and strategies only ever see the real constituents on each date.

The cache + `data.js` are **gitignored / regenerable**. On a fresh machine, put your key
in `.env` (`POLYGON_API_KEY=...`), run **`python researchv2/polygon_fetch.py`** and
**`polygon_ref.py`** to download the cache, then open via `launch.bat`/`serve.py`.
`refresh.py` pulls any new session from Polygon on open — or serves the cache if it can't.

**Honest caveats:**
- **Market cap** uses *latest-known* shares × past price — approximate historically
  (ignores buybacks/issuance; splits cancel via adjusted prices).
- **Survivorship is handled** (delisted names + PIT masking); broader/foreign is roadmap.
- **Universe:** S&P 500 (US large-cap) for now.

## Architecture (and where it's going)

The browser app is a **metric-blind core**: size and color are each just a
normalized number from a dropdown — the renderer doesn't know or care what the
number *means*. Each metric is a self-sourcing **provider** in the data layer, so
adding a metric is a new provider with zero change to the renderer.

`granularity` is a data-layer parameter (only `daily` implemented). Money-flow metrics
(CMF, net flow, flow-MACD) already exist. The roadmap — all of which slots into the same
core via new providers — is: **real signed-dollar flow** (Polygon tick trades, replacing
the MFM proxy), a **world-map** view (circles at company HQs), a **broader / foreign**
universe, and eventually **1-minute** granularity (Polygon has the bars).
