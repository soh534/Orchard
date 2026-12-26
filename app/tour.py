# -*- coding: utf-8 -*-
"""THE TOUR: the README's pictures, made by the app's own page. It stands a proving instance (proving.Instance: the server on a frozen copy of
the machine's price data, nothing asked of the vendor), opens the real page in a headless browser as the suite does, does with the mouse and the
keyboard what a person would, and writes what the page showed into docs/media: stills as PNG, moving pictures as GIF. No picture is touched by
hand; when the page changes, the tour is run again.

NOTHING OF A PERSON'S IS IN A PICTURE: the instance stands on a folder made for this run and removed with it - no saved strategy, mix, line,
book or watched name, no broker's file, no setting of the machine (proving.bench, proving.env). The tour asks the running instance where its
saved work, its ledgers and its broker's files stand and what it holds, and films nothing unless every one is in that folder and empty (stands_alone).

A MOVING PICTURE IS A LIST OF (what the page showed, how long it stays). The tour waits for the page to finish each thing before it looks, and
the wait is not in the picture: a frame's length is how long a reader needs it. A headless page shows no mouse pointer, so each frame has one
drawn where the mouse stands - the one thing in a picture that the page did not draw.

A PICTURE IS READ AT THE WIDTH A README IS DRAWN (README): the page's size is chosen for it, and a chart is filmed only in the candles the page
itself chose for its window, far enough apart there to be told from each other (Hand.readable). A test covers its whole history whatever window
the chart shows. A scene whose facts the instance does not hold (Lacks) writes no picture and says which; the others go on.

  python app/tour.py --film            every scene
  python app/tour.py --film <scene>    one of them: overview, map, measure, clusters, rule, universe, figures, events
"""
import io
import json
import os
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT / "library"))                 # THE one hop: app -> library
import env  # noqa: E402,F401                        # where this process stands: where its starter named it, else a session's own (env.stand_as)
import modes  # noqa: E402
import paths  # noqa: E402
import proving  # noqa: E402

PORT = 8816
MEDIA = ROOT / "docs" / "media"
README = 880                                              # the width a README is drawn at, in px: what every picture is made to be read at
VIEW = {"width": 1200, "height": 750}                     # the page's size: its words stay readable drawn at README
SHARP = 2                                                 # a still's pixels to one of the page's: its small words are sharp on any screen
FILM = (VIEW["width"], VIEW["height"])                    # a moving picture's size
APART = 2                                                 # the least distance between two candles of a chart, in px at README: closer ones cannot be told apart (Hand.readable)
COLOURS = 128                                             # a moving picture's palette, one for all its frames, so a part that did not change costs nothing
WATCHED = ("AAPL", "JPM", "KO", "MSFT", "NVDA", "XOM")    # the example watchlist, put on the tour's own instance through the page: well-known companies, no one's list
EVENTS = {"earnings": "E", "ipos": "IPO", "divs": "DIV"}  # the Events pane's sources (library/events.py SOURCES), and the mark the pane gives a row of each
BEAT, READ, HOLD, END = 60, 250, 1500, 2200               # how long a frame stays, in ms: the pointer on its way, a change to be read, a whole new picture, the last frame


def alone(state, at):
    """The tour's instance's state: a research bench's (empty, everything it names in `state`), and the computer's record its own too. -> its environment."""
    return dict(proving.bench(state, at), ORCHARD_COMPUTER=str(Path(state) / "computer"))


def stands_alone(inst):
    """THE RUNNING INSTANCE'S OWN WORD that nothing of a person's is in it: where its saved work, ledgers and broker's files stand is inside the
    folder made for it, and its lists are empty. Raises otherwise, so no picture is made."""
    home = Path(inst.state).resolve()
    at = paths.ask_landing(inst.port, "do=page")["locations"]
    out = [n for n in ("saved work", "ledgers", "broker") if not Path(at[n]).resolve().is_relative_to(home)]
    if out:
        raise RuntimeError("the tour's instance reads %s outside the folder made for it: no picture is made" % ", ".join(out))
    for path, key in (("/saved", "strategies"), ("/mixes", "mixes"), ("/books", "books"), ("/watchlist", "names")):
        code, got, _secs = inst.ask(path)
        if code != 200 or json.loads(got)[key]:
            raise RuntimeError("the tour's instance does not answer %s with an empty list: no picture is made" % path)


class Lacks(Exception):
    """What a scene shows that the instance does not hold, in words: the scene writes no picture and the tour goes on."""


def holds_events(inst):
    """THE RUNNING INSTANCE'S OWN WORD that every source of the Events pane is known to it whole, with rows: a frozen instance asks no source, it
    answers from the asks this machine kept by its moment. Raises Lacks otherwise, naming each source and how much of it is missing (never the
    refusal's own words: they can name what someone else on the machine asked for)."""
    code, got, _secs = inst.ask("/events")
    if code != 200:
        raise Lacks("the instance does not answer its events (HTTP %s)" % code)
    fed, out = json.loads(got), []
    for s in EVENTS:
        a = fed[s]
        if not a.get("rows"):
            out.append("%s: %s" % (s, "nothing of it is held" if "rows" not in a else "no row"))
        elif "missing" in a:
            out.append("%s: %d parts not held, %d not refreshed" % (s, len(a["missing"]), len(a["stale"])))
    if out:
        raise Lacks("; ".join(out))


class Film:
    """A moving picture being made: the frames looked at so far, each with how long it stays (ms); a look that shows nothing new lengthens the last one."""

    def __init__(self, page):
        self.page, self.frames = page, []

    def look(self, ms, at, pressed=False):
        from PIL import Image, ImageChops
        im = Image.open(io.BytesIO(self.page.screenshot())).convert("RGB")
        im = pointer(im.resize(FILM, Image.LANCZOS), at, pressed)
        if self.frames and ImageChops.difference(im, self.frames[-1][0]).getbbox() is None:
            self.frames[-1][1] += ms
            return
        self.frames.append([im, ms])

    def write(self, name):
        from PIL import Image
        some = [f for f, _ms in self.frames[::max(1, len(self.frames) // 12)]] + [self.frames[-1][0]]
        sheet = Image.new("RGB", (FILM[0], FILM[1] * len(some)))
        for i, f in enumerate(some):
            sheet.paste(f, (0, i * FILM[1]))
        few = COLOURS // 4                                 # most of the palette by how much of the picture a colour fills, a part by how far apart colours stand: a small word keeps its own
        wide, far = (sheet.quantize(n, method=m, dither=Image.Dither.NONE).getpalette()[:3 * n] for n, m in ((COLOURS - few, Image.Quantize.MEDIANCUT), (few, Image.Quantize.MAXCOVERAGE)))
        palette = Image.new("P", (1, 1))
        palette.putpalette(wide + far)
        flat = [f.quantize(palette=palette, dither=Image.Dither.NONE) for f, _ms in self.frames]
        flat[0].save(MEDIA / name, save_all=True, append_images=flat[1:], duration=[ms for _f, ms in self.frames], loop=0, optimize=True, disposal=1)
        said(name, FILM, "%d frames, %.1f s" % (len(flat), sum(ms for _f, ms in self.frames) / 1000))


def pointer(im, at, pressed):
    """The mouse's mark drawn on a picture of the page, its tip at `at`; `pressed`: a ring around the tip."""
    from PIL import ImageDraw
    d, (x, y) = ImageDraw.Draw(im), at
    if pressed:
        d.ellipse((x - 14, y - 14, x + 14, y + 14), outline=(255, 209, 102), width=3)
    d.polygon([(x + a * 1.2, y + b * 1.2) for a, b in ((0, 0), (0, 17), (4, 13.5), (7, 20), (10, 18.6), (7.2, 12.4), (12.4, 12.4))], fill=(255, 255, 255), outline=(0, 0, 0), width=2)
    return im


class Hand:
    """What a person does with the page, by the mouse and the keyboard; while `film` is set, what the page shows on the way is looked at."""

    def __init__(self, page, inst):
        self.page, self.inst, self.film, self.at = page, inst, None, (VIEW["width"] / 2, VIEW["height"] / 2)

    def look(self, ms, pressed=False):
        if self.film:
            self.readable()
            self.film.look(ms, self.at, pressed)

    def readable(self):
        """A PICTURE'S CANDLES CAN BE TOLD APART: the page chooses the candles for the window a scene asks for, and a chart whose candles stand
        closer than APART at the width a README is drawn stops the tour - the scene asks for another window or gives the chart more room,
        never for candles the page did not choose."""
        px = self.page.evaluate("""() => { const W = _drawnWin, s = $("priceChart");
            return W && s && s.closest("#dock") && s.clientWidth ? (s.clientWidth - PLOT_PL - PLOT_PR) / (W.b - W.a + 1) : null; }""")
        if px is not None and px * README / VIEW["width"] < APART:
            raise RuntimeError("the chart's candles stand %.1f px apart at the width a README is drawn, not %.1f: no picture is made" % (px * README / VIEW["width"], APART))

    def quiet(self, secs=120):
        """The page has done what it was asked and moves no more: nothing in its task layer at two looks in a row, then two pictures in a row the
        same (the map's boxes slide to their places)."""
        done = 0
        until = time.time() + secs
        while done < 2:
            if time.time() > until:
                raise RuntimeError("the page did not finish what it was asked in %d s" % secs)
            time.sleep(0.12)
            done = done + 1 if self.page.evaluate("() => { const T = taskLayer(); return !T.heavy && !T.queued.length && !Object.keys(T.tasks).length; }") else 0
        was = None
        while True:
            now = self.page.screenshot()
            if now == was:
                return now
            if time.time() > until:
                raise RuntimeError("the page did not come to rest in %d s" % secs)
            was = now
            time.sleep(0.1)

    def to(self, x, y):
        (x0, y0), n = self.at, 2 if self.film else 1
        for i in range(1, n + 1):
            k = i / n
            k = k * k * (3 - 2 * k)
            self.at = (x0 + (x - x0) * k, y0 + (y - y0) * k)
            self.page.mouse.move(*self.at)
            self.look(BEAT)

    def over(self, sel):
        e = self.page.locator(sel).first
        e.wait_for()
        e.scroll_into_view_if_needed()
        b = e.bounding_box()
        self.to(b["x"] + min(b["width"] / 2, 60), b["y"] + b["height"] / 2)
        return e

    def press(self, sel, ms=READ):
        self.over(sel)
        self.page.mouse.down()
        self.look(BEAT, pressed=True)
        self.page.mouse.up()
        self.quiet()
        self.look(ms)

    def choose(self, sel, words, ms=READ):
        """A menu's item by its words, once the menu offers it (a menu's items can wait on the server). A headless page draws no open menu, so the item is chosen without one."""
        e = self.over(sel)
        self.look(BEAT, pressed=True)
        until = time.time() + 60
        while True:
            offered = e.evaluate("e => [...e.options].filter(o => !o.disabled).map(o => o.textContent.trim())")
            got = [o for o in offered if o == words] or [o for o in offered if o.startswith(words + " ")]
            if got:
                break
            if time.time() > until:
                raise RuntimeError("the menu %s does not offer %r: %s" % (sel, words, offered))
            time.sleep(0.2)
        e.select_option(label=got[0])
        self.quiet()
        self.look(ms)

    def write(self, sel, text, ms=READ):
        self.over(sel).click(click_count=3)
        self.page.keyboard.type(text)
        self.page.keyboard.press("Tab")
        self.quiet()
        self.look(ms)

    def drag(self, x0, y0, x1, y1):
        self.to(x0, y0)
        self.page.mouse.down()
        self.page.mouse.move((x0 + x1) / 2, (y0 + y1) / 2, steps=5)
        self.page.mouse.move(x1, y1, steps=5)
        self.page.mouse.up()
        self.at = (x1, y1)
        self.quiet()

    # the page's own places

    def dock(self, name):
        self.press('#dockBar button:text-is("%s")' % name)

    def find(self, ticker):
        self.write("#search", ticker)
        self.page.locator("#search").press("Enter")
        self.quiet()

    def period(self, name):
        self.press('#stockPeriod button:text-is("%s")' % name)

    def chart(self, ticker, back):
        """A stock's chart alone on the page, over the window that goes `back`, in the candles the page chooses for it."""
        self.dock("Chart")
        self.dock("Treemap")
        self.find(ticker)
        self.period(back)

    def date(self):
        """The date the map stands at (a measure over a window shows the window's two ends: the later one)."""
        return self.page.locator("#date").inner_text().split("\u2192")[-1].strip()[:10]

    def back_to(self, date):
        """The map's date dragged back along its slider, to the first place at or before `date`."""
        b = self.page.locator("#slider").bounding_box()
        y, x, end = b["y"] + b["height"] / 2, b["x"] + b["width"] - 8, b["x"] + 8 + (b["width"] - 16) * 0.24
        self.to(x, y)
        self.page.mouse.down()
        n = 2                                              # each is a whole new picture in the file, and none is there to be read
        for i in range(1, n + 1):
            self.at = (x + (end - x) * i / n, y)
            self.page.mouse.move(*self.at)
            self.quiet()
            self.look(BEAT * 2, pressed=True)
        while self.date() > date:
            self.at = (self.at[0] - 1, y)
            self.page.mouse.move(*self.at)
            self.quiet()
        self.page.mouse.up()
        self.quiet()

    def forward(self, candles=1):
        """The map's date stepped forward by its button, each step waited for."""
        for _ in range(candles):
            self.page.locator("#fwd").click()
            self.quiet()

    def pane(self, name, onto, x, y):
        """A pane moved by its tab: dropped at a place of another (`onto`), x and y across and down it from 0 to 1 - an edge puts it beside."""
        tab, b = self.page.locator('.dtab:has-text("%s")' % name).bounding_box(), self.page.locator(onto).bounding_box()
        self.drag(tab["x"] + 20, tab["y"] + 8, b["x"] + b["width"] * x, b["y"] + b["height"] * y)

    def fold(self):
        """Each open pane's controls folded to their first row: the pictures get the room."""
        for f in self.page.locator(".dfold").all():
            b = f.bounding_box()
            self.to(b["x"] + b["width"] / 2, b["y"] + b["height"] / 2)
            self.page.mouse.click(*self.at)
            self.quiet()

    def add(self, what, number=None):
        """An indicator, a rule or a strategy added to the chart from its add row."""
        self.choose("#indType", what)
        if number is not None:
            self.write("#indPeriod", str(number))
        self.press("#indAdd")

    def cell(self, row, field):
        return '#ruleEd [data-p="%s"][data-f="%s"]' % (row, field)

    def pick(self, row, field, words, ms=READ):
        self.choose(self.cell(row, field), words, ms)

    def button(self, act, row):
        self.press('#ruleEd button[data-act="%s"][data-p="%s"]' % (act, row), BEAT * 2)

    def still(self, name):
        """What the page shows at rest, the mouse out of its way."""
        from PIL import Image
        self.page.mouse.move(VIEW["width"] - 2, 2)
        self.quiet()
        self.readable()
        im = Image.open(io.BytesIO(self.quiet())).convert("RGB")
        im.save(MEDIA / name, optimize=True)
        said(name, im.size)


def said(name, size, more=""):
    print("%s: %d x %d, %.2f MB%s" % (name, size[0], size[1], (MEDIA / name).stat().st_size / 1e6, ", " + more if more else ""), flush=True)


def overview(h):
    """The market two ways, as a map by sector and as circles that moved together, beside a stock's chart."""
    h.dock("Chart")
    h.pane("Chart", "#mappane", .95, .5)
    h.find("GOOGL")
    h.period("3M")
    for what, n in (("SMA", 20), ("SMA", 50), ("RSI", 14)):
        h.add(what, n)
    h.dock("Clustering")
    h.pane("Clustering", "#mappane", .5, .95)
    h.fold()
    h.still("overview.png")


def market(h):
    """The S&P 500 as a map: the ways it can be grouped, one after another, then the spring of 2020 by which stocks had moved together until each date."""
    h.film = Film(h.page)
    h.look(HOLD)
    for way in ("none", "ranked baskets", "cluster tree", "all clusters"):
        h.choose("#mapGroup", way, HOLD)
    h.choose("#cmWindow", "all history", HOLD)
    h.fold()                                               # the boxes get the room: their names are read while the date moves
    h.look(READ)
    h.back_to("2020-02-21")
    h.look(HOLD)
    h.over("#fwd")
    while h.date() < "2020-04-24":                         # a frame every fourth candle: the eye follows the colours, the file stays small
        h.forward(4)
        h.look(450)
    h.look(END)
    h.film.write("map.gif")


def measure(h):
    """The map as a way to read the market: near the low of March 2020, the names ordered by how much each had moved with the market, coloured by what each had lost."""
    h.back_to("2020-02-21")
    while h.date() < "2020-03-24":                         # the moment the candle of 23 March ends
        h.forward()
    h.film = Film(h.page)
    h.look(HOLD)
    h.choose("#sizeMetric", "Beta vs SPY", BEAT * 2)
    h.choose("#tileWindow", "\u2212126 candles", HOLD)
    h.choose("#mapGroup", "none", END)
    h.choose("#mapGroup", "ranked baskets", READ)
    h.write("#rankN", "100", READ)
    h.fold()
    h.look(END * 2)
    h.film.write("measure.gif")


def rule(h):
    """The README's second rule, made in the editor on one stock's chart, and its test."""
    pg = h.page
    h.chart("AAPL", "3M")
    for what, n in (("SMA", 20), ("SMA", 50), ("SMA", 200), ("RSI", 14), ("ATR", 14)):
        h.add(what, n)
    h.choose("#indType", "buy / sell rules")
    h.film = Film(pg)
    h.look(600)
    h.press("#indAdd")
    h.button("addl", "buy")
    row = "buy.0.while.0"
    h.pick(row, "chip", "SMA 20")
    h.pick(row, "what", "crosses above")
    h.pick("buy.0.when", "obj", "SMA 50")              # a line's moment stands in a row of its own
    h.pick("buy.0", "exec", "at the next open")
    h.button("addc", "buy.0")
    h.pick(row, "chip", "candle")
    h.pick(row, "part", "close")
    h.pick(row, "what", "is above")
    h.pick(row, "obj", "SMA 200")
    h.button("addc", "buy.0")
    row = "buy.0.while.1"
    h.pick(row, "chip", "RSI 14")
    h.pick(row, "what", "is above")
    h.write(h.cell(row, "num"), "70")
    h.press(h.cell(row, "not"))
    h.button("addl", "sell")
    row = "sell.0.while.0"
    h.pick(row, "chip", "SMA 20")
    h.pick(row, "what", "crosses below")
    h.pick("sell.0.when", "obj", "SMA 50")
    h.pick("sell.0", "exec", "at the next open")
    h.button("addl", "sell")
    row = "sell.1.while.0"
    h.pick(row, "chip", "candle")
    h.pick(row, "part", "close")
    h.pick(row, "what", "crosses above")
    row = "sell.1.when"
    h.pick(row, "obj", "the position's entry price")
    h.press(h.cell(row, "obj.addOn"))
    h.write(h.cell(row, "obj.addK"), "3")
    h.pick(row, "obj.addChip", "ATR 14")
    h.pick("sell.1", "act", "sells a share")
    h.write(h.cell("sell.1", "partPct"), "50")
    h.pick("sell.1", "exec", "at the next open", 900)
    h.press('#ruleEd button[data-act="close"]')
    h.choose(".sigsel select", "rule", 900)
    h.fold()
    h.over('#dockBar button:text-is("Strategy")')
    pg.mouse.down()
    h.look(BEAT, pressed=True)
    pg.mouse.up()
    tested(h)
    h.look(1600)
    falls(h)
    h.film.write("rule.gif")
    h.film = None
    widen(h, pg.evaluate("() => $('monthGrid').scrollWidth - $('monthGrid').clientWidth") + 6)   # its months whole
    b = pg.locator("#sideDD").bounding_box()
    h.to(b["x"] + 200, b["y"] + 60)
    pg.mouse.wheel(0, -2000)                               # back to them, from the list of falls
    h.still("test.png")


def clusters(h):
    """The market as circles of stocks that moved together: into one, its members' lines on the chart, one member's candles."""
    pg = h.page

    def circle(name):
        """The circle that holds a name, where it stands on the page: its middle, its radius, a place in it that is no circle's or name's inside it, the name's own place."""
        return pg.evaluate("""n => { const its = _cmw.lay.items, V = paneVis.value, z = paneZ(), b = $("comovemap").getBoundingClientRect();
            const it = [...its.values()].find(i => i.t && tickerOf(i.t) === n), c = its.get(it.par), x = z.tx + z.k * V.px(c), y = z.ty + z.k * V.py(c), r = z.k * V.prr(c);
            const free = d3.range(0, 2 * Math.PI, 0.1).map(a => ({ x: x + 0.95 * r * Math.sin(a), y: y - 0.95 * r * Math.cos(a) })).find(p => { const q = cmvPick(p); return q && q.vid === c.id; });
            return { x: b.x + x, y: b.y + y, r, free: free && [b.x + free.x, b.y + free.y], name: [b.x + z.tx + z.k * V.px(it), b.y + z.ty + z.k * V.py(it)],
                     mid: [b.x + b.width / 2, b.y + (CMV_TOP + b.height - CMV_FOOT) / 2], room: cmvRoom(b.height) / 2 }; }""", name)

    def click(x, y, ms):
        h.to(x, y)
        pg.mouse.down()
        h.look(BEAT, pressed=True)
        pg.mouse.up()
        h.quiet()
        h.look(ms)
    h.dock("Clustering")
    h.dock("Chart")
    h.dock("Treemap")
    h.pane("Chart", "#comovepane", .95, .5)
    h.find("SPY")
    h.period("3M")
    h.fold()
    h.film = Film(pg)
    h.look(1200)
    c = circle("AMD")
    grown = c["room"] * 0.8
    k = grown / c["r"]
    h.to(*(m + (a - m) * k / (k - 1) for a, m in zip((c["x"], c["y"]), c["mid"])))   # the wheel holds still what is under the pointer: from here the circle, grown, stands in the pane's middle
    while c["r"] < grown * 0.95:
        pg.mouse.wheel(0, -160)
        h.quiet()
        h.look(140)
        c = circle("AMD")
    h.look(900)
    click(*c["free"], END)
    click(*circle("AMD")["name"], END)
    h.film.write("clusters.gif")


def tested(h, secs=1800):
    """The Strategy pane shows a finished test: its trades counted, and the page at rest."""
    h.page.wait_for_function("() => /Trades \\(\\d+\\)/.test(document.getElementById('tradesHdr').textContent)", timeout=secs * 1000)
    h.quiet(600)


def falls(h):
    """The Strategy pane's months scrolled past, to its list of the worst falls."""
    box, head = h.page.locator("#sideDD").bounding_box(), h.page.locator("#ddHdr").bounding_box()
    h.to(box["x"] + 12, box["y"] + 90)                      # at the edge, over no figure
    h.page.mouse.wheel(0, head["y"] - box["y"])
    h.quiet()
    h.look(END)


def widen(h, by):
    """The Strategy pane made wider by so many px of the page, the chart beside it narrower."""
    b = h.page.locator(".dsplit-h").first.bounding_box()
    x, y = b["x"] + b["width"] / 2, b["y"] + b["height"] / 2
    h.drag(x, y, x - by, y)


def universe(h):
    """The README's third rule over the S&P 500's members, up to 10 at once, and its test."""
    h.chart("AAPL", "1Y")
    h.add("return", 60)
    h.add("buy / sell rules")
    for side, word, n in (("buy", "enters the top", "10"), ("sell", "leaves the top", "20")):
        h.button("addl", side)
        row = side + ".0.while.0"
        h.pick(row, "chip", "return 60")
        h.pick(row, "rank", "its rank in S&P 500")
        h.pick(row, "what", word)
        h.write(h.cell(side + ".0.when", "num"), n)
        h.pick(side + ".0", "exec", "at the next open")
    h.press('#ruleEd button[data-act="close"]')
    h.dock("Strategy")
    h.add("buy / sell strategy")
    h.choose('#ruleEd [data-f="ofRule"]', "rule")
    h.choose('#ruleEd [data-f="universe"]', "S&P 500")
    t0 = time.time()
    box = h.page.locator('#ruleEd [data-f="slots"]')       # not through quiet: the test it starts takes longer than a page's ordinary ask
    box.fill("10")
    box.press("Tab")
    tested(h)
    print("the test over the S&P 500 took %.0f s" % (time.time() - t0), flush=True)
    h.press('#ruleEd button[data-act="close"]')
    h.fold()
    widen(h, 85)
    falls(h)
    h.still("universe.png")


def figures(h):
    """A company's quarters, from its filings."""
    h.chart("MSFT", "3M")
    h.dock("Fundamentals")
    h.page.wait_for_selector("#fundBody svg", timeout=60000)
    h.still("figures.png")


def events(h):
    """What is coming in the market - earnings, listings, dividends, the economy's dates - beside one stock's chart with its past earnings marked.
    The names whose dividends are listed are the instance's own watchlist's (library/events.py sources), and that list is this scene's."""
    h.dock("Chart")
    for ticker in WATCHED:
        h.find(ticker)
        h.press("#watchAdd")
    holds_events(h.inst)
    h.dock("Events")
    h.pane("Events", "#stockpane", .95, .5)
    h.dock("Treemap")
    h.choose("#evUniv", "S&P 500")
    h.period("3M")
    h.press("#showEarn")
    h.fold()
    shown = h.page.evaluate("() => eventsModelOf().ev.map(e => e.badge)")
    if not set(EVENTS.values()) <= set(shown):             # held, and none of it ahead
        raise Lacks("the pane lists no coming row marked " + ", ".join(sorted(set(EVENTS.values()) - set(shown))))
    h.still("events.png")


SCENES = {"overview": overview, "map": market, "measure": measure, "clusters": clusters, "rule": rule, "universe": universe, "figures": figures, "events": events}


def scene(browser, inst, name):
    """One scene on a page of its own: nothing of the one before is on it."""
    t0, errors = time.time(), []
    ctx = browser.new_context(viewport=VIEW, device_scale_factor=SHARP, color_scheme="dark")
    pg = ctx.new_page()
    pg.set_default_timeout(60000)
    pg.on("pageerror", lambda e: errors.append(str(e)))
    pg.goto("http://127.0.0.1:%d/index.html" % inst.port, wait_until="domcontentloaded", timeout=120000)
    pg.wait_for_function("() => typeof mapLanded === 'function' && !!window.__bootWindow && mapLanded()", timeout=120000)
    pg.evaluate("async () => { await window.__bootWindow; }")   # the layout the page opens with stands before anything is pressed
    h = Hand(pg, inst)
    h.press("#hdrClps")                                    # the page's own compact header: the panes get the height
    try:
        SCENES[name](h)
    except Lacks as ex:
        print("scene %s: no picture is made, the instance lacks what it shows - %s" % (name, ex), flush=True)
    if errors:
        raise RuntimeError("the page threw while %s was made: %s" % (name, errors[:3]))
    ctx.close()
    print("scene %s: %.0f s" % (name, time.time() - t0), flush=True)


def film(names):
    from playwright.sync_api import sync_playwright
    MEDIA.mkdir(parents=True, exist_ok=True)
    for k in ("ORCHARD_SUP_PID", "ORCHARD_ANSWERING_PORT"):   # a supervisor's words to its children: the tour is no one's child
        os.environ.pop(k, None)
    t0 = time.time()
    inst = proving.Instance(proving.moment(), made=alone, port=PORT)
    try:
        stands_alone(inst)
        with sync_playwright() as pw:
            b = pw.chromium.launch(headless=True)
            for name in names:
                scene(b, inst, name)
            b.close()
    finally:
        inst.stop()
    print("the tour: %.0f s" % (time.time() - t0), flush=True)


MODES = {"--film": {"[scene]": tuple(SCENES)}}

if __name__ == "__main__":
    _mode, _opt = modes.asked(sys.argv[1:], MODES, "app/tour.py")
    film([_opt["scene"]] if "scene" in _opt else list(SCENES))
