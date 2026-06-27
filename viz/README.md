# Market Explorer

A time-scrubbable, configurable map of the market — a Finviz-style treemap of the
S&P 500 where you drag a slider through history and watch sectors and stocks
heat up and cool down. Built entirely from free daily data.

## How to open it

**Easiest — double-click `launch.bat`.** It starts a tiny local server and opens
your browser to the map. The console window staying open = the server running;
close it to stop.

Or from a terminal: `python viz/serve.py --open`

- Needs **internet** (it loads the d3 [Data-Driven Documents] charting library from
  a CDN); all the market data is **local**.
- On a new trading day, the first open **auto-fetches** the latest data (~1–2 min,
  once). Every open/refresh after that is instant — it only re-downloads when
  there's genuinely a new session.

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

`build_data.py` is the **data layer**. It assembles `data.js` from:
- daily closes — `../data/sp500_closes.parquet`,
- shares outstanding / market cap — fetched once from Yahoo (`fundamentals.json`),
- sectors & names — `../data/sp500_members.csv`,
- S&P 500 drawdown episodes for the timeline (computed from SPY, not hardcoded).

`data.js`, `fundamentals.json`, and the parquets are **gitignored / regenerable**.
After a `git pull` on a fresh machine, run **`python viz/build_data.py`** before
opening (or just open via `launch.bat`/`serve.py`, which rebuilds if needed).

**Honest caveats:**
- **Market cap** uses *current* shares × past price — approximate historically
  (ignores buybacks/issuance; splits cancel out via split-adjusted prices).
- **Survivorship:** scrubbing back shows *today's* S&P members as they were then,
  silently omitting names that have since dropped out. Fine for a viz, not a backtest.
- **Universe:** S&P 500 (US large-cap) only for now.

## Architecture (and where it's going)

The browser app is a **metric-blind core**: size and color are each just a
normalized number from a dropdown — the renderer doesn't know or care what the
number *means*. Each metric is a self-sourcing **provider** in the data layer, so
adding a metric is a new provider with zero change to the renderer.

`granularity` is a data-layer parameter (only `daily` implemented). The roadmap —
all of which slots into the same core via new providers — is: a **volume / money-flow**
metric, a **world-map** view (circles at company HQs), a **broader / foreign**
universe, and eventually **1-minute** granularity (recent-only on free data).
