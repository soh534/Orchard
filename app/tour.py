# -*- coding: utf-8 -*-
"""THE TOUR: the README's pictures, made by the app's own page. It stands a proving instance (proving.Instance: the server on a frozen copy of
the machine's price data, nothing asked of the vendor), opens the real page in a headless browser as the suite does, does with the mouse and the
keyboard what a person would, and writes what the page showed into docs/media: stills as PNG, moving pictures as GIF. No picture is touched by
hand; when the page changes, the tour is run again.

NOTHING OF A PERSON'S IS IN A PICTURE: the instance stands on a folder made for this run and removed with it - no saved strategy, mix, line,
book or watched name, no broker's file, no setting of the machine (proving.bench, proving.env). The tour asks the running instance where its
saved work, its ledgers and its broker's files stand and what it holds, and films nothing unless every one is in that folder and empty (stands_alone).

A MOVING PICTURE IS A LIST OF (what the page showed, how long it stays). The tour waits for the page to finish each thing before it looks, and
the wait is not in the picture: a frame's length is how long a reader needs it. Two things in a moving picture the page did not draw. A headless
page shows no mouse pointer, so each frame has one drawn where the mouse stands. And a film that says what it does (Film.say) has a strip under the
page's picture, never over it, holding one line: what is asked of the page, then in quieter words what is set to answer it.

A PICTURE AND THE WORDS UNDER IT AGREE: the page's words are read with every picture (Hand.picture), and the tour stops where one of them is a
fault's (FAULTS), or where a line names a date the page does not show in that picture (Film.look).

A PICTURE IS READ AT THE WIDTH A README IS DRAWN (README): the page's size is chosen for it, and a chart is filmed only in the candles the page
itself chose for its window, far enough apart there to be told from each other (Hand.readable). A test covers its whole history whatever window
the chart shows. A scene whose facts the instance does not hold (Lacks) writes no picture and says which; the others go on.

  python app/tour.py --film            every scene
  python app/tour.py --film <scene>    one of them: overview, map, clusters, rule, universe, figures, events
"""
import calendar
import io
import json
import os
import re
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
FILM = (VIEW["width"], VIEW["height"])                    # the page's picture in a moving one
STRIP = 46                                                # the height of the strip under it, in a film that says what it does
FONT = Path(os.environ["SystemRoot"]) / "Fonts" / "segoeui.ttf"   # the strip's letters: Windows' own font; without it no film that speaks is made
APART = 2                                                 # the least distance between two candles of a chart, in px at README: closer ones cannot be told apart (Hand.readable)
COLOURS = 128                                             # a moving picture's palette, one for all its frames, so a part that did not change costs nothing
WATCHED = ("AAPL", "JPM", "KO", "MSFT", "NVDA", "XOM")    # the example watchlist, put on the tour's own instance through the page: well-known companies, no one's list
EVENTS = {"earnings": "E", "ipos": "IPO", "divs": "DIV"}  # the Events pane's sources (library/events.py SOURCES), and the mark the pane gives a row of each
FAULTS = re.compile("NaN|(?i:undefined|error)")           # what a page writes where a value is missing or an ask failed: no picture is made of it
MONTHS = r"\b(?:%s)\b" % "|".join(m for m in calendar.month_name if m)
NAMED = re.compile(r"(?:\b\d{1,2} )?%s \d{4}\b" % MONTHS)   # a date as a line under a film writes it, "19 February 2020" or "February 2020": Hand.picture says the page's own the same way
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
    """A moving picture being made: the frames looked at so far, each with how long it stays (ms) and the line it was looked at under; a look that
    shows nothing new lengthens the last one. A film that says a line has the strip under every one of its frames, one that says none has no strip."""

    def __init__(self):
        self.frames, self.line, self.looks = [], None, 0

    def say(self, asked, how):
        """The line under the picture from here on: what is asked of the page, and in quieter words what is set to answer it. A date in it is
        written as NAMED reads one, so that every look can hold it to the page's own."""
        if not FONT.is_file():
            raise RuntimeError("the strip's font is not on this machine (%s): no picture is made" % FONT)
        line = "%s  %s" % (asked, how)
        if re.search(MONTHS + r"|\b\d{4}\b", NAMED.sub("", line)):
            raise RuntimeError("the line %r holds a date the tour cannot read: no picture is made" % line)
        self.line = (asked, how)

    def look(self, shot, shows, ms, at, pressed=False):
        """A picture of the page (`shot`) taken in under the line that stands. Every date the line names is one the page shows in that very picture
        (`shows`, Hand.picture), or the tour stops: no line is ever read under another date's picture."""
        from PIL import Image, ImageChops
        for named in NAMED.findall("  ".join(self.line or ())):
            if named not in shows:
                raise RuntimeError("the line %r names %s and stands under a picture of %s: no picture is made" % (self.line[0], named, " / ".join(shows) or "no date"))
        self.looks += 1
        im = Image.open(io.BytesIO(shot)).convert("RGB")
        im = pointer(im.resize(FILM, Image.LANCZOS), at, pressed)
        if self.frames and self.frames[-1][2] == self.line and ImageChops.difference(im, self.frames[-1][0]).getbbox() is None:
            self.frames[-1][1] += ms
            return
        self.frames.append([im, ms, self.line])

    def write(self, name):
        from PIL import Image
        frames = [f for f, _ms, _line in self.frames]
        if any(line for _f, _ms, line in self.frames):
            frames = [captioned(f, line) for f, _ms, line in self.frames]
        size, stays = frames[0].size, [ms for _f, ms, _line in self.frames]
        some = frames[::max(1, len(frames) // 12)] + [frames[-1]]
        sheet = Image.new("RGB", (size[0], size[1] * len(some)))
        for i, f in enumerate(some):
            sheet.paste(f, (0, i * size[1]))
        few = COLOURS // 4                                 # most of the palette by how much of the picture a colour fills, a part by how far apart colours stand: a small word keeps its own
        wide, far = (sheet.quantize(n, method=m, dither=Image.Dither.NONE).getpalette()[:3 * n] for n, m in ((COLOURS - few, Image.Quantize.MEDIANCUT), (few, Image.Quantize.MAXCOVERAGE)))
        palette = Image.new("P", (1, 1))
        palette.putpalette(wide + far)
        flat = [f.quantize(palette=palette, dither=Image.Dither.NONE) for f in frames]
        flat[0].save(MEDIA / name, save_all=True, append_images=flat[1:], duration=stays, loop=0, optimize=True, disposal=1)
        said(name, size, "%d frames, %.1f s, %d looks, each searched for a fault's word and its line's dates" % (len(flat), sum(stays) / 1000, self.looks))


def captioned(im, line):
    """A picture of the page with the strip under it, and on the strip the line it was looked at under (none said yet: the strip is empty)."""
    from PIL import Image, ImageDraw, ImageFont
    out = Image.new("RGB", (im.width, im.height + STRIP), (22, 27, 34))
    out.paste(im, (0, 0))
    if line:
        d, x, y = ImageDraw.Draw(out), 14, im.height + STRIP / 2
        for words, size, ink in zip(line, (20, 16), ((255, 255, 255), (160, 170, 182))):
            font = ImageFont.truetype(str(FONT), size)
            d.text((x, y), words, font=font, fill=ink, anchor="lm")
            x += d.textlength(words, font=font) + 22
        if x > im.width:
            raise RuntimeError("the line %r is %d px longer than the picture is wide: no picture is made" % (" ".join(line), x - im.width))
    return out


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
            self.film.look(*self.picture(), ms, self.at, pressed)

    def picture(self, secs=30):
        """What the page shows, and the dates its map shows it at, in words: the candle the shown map stands at and, while its groups are held at a
        moment, that one. The page's words are read before the picture and after it and are the same, so they are the picture's own; a fault's
        word among them (FAULTS) stops the tour."""
        self.readable()
        until, was, shot = time.time() + secs, None, None
        while True:
            now = self.page.evaluate("""() => { const T = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT), out = [], seen = e => e.checkVisibility({ visibilityProperty: true });
                while (T.nextNode()) { const e = T.currentNode.parentElement, menu = e.closest("select"), item = e.closest("option");
                    if (!e.closest("script, style") && seen(menu || e) && (!menu || (item && item.selected))) { out.push(T.currentNode.data); } }
                for (const e of document.querySelectorAll("input, textarea")) { if (seen(e)) { out.push(e.value); } }
                const F = mapFrame.value, M = treemapModel.value, drawn = F && M && !M.wait && $("date").textContent.endsWith(paneLabel("map", F.i));   // the frame asked for is the one drawn: it waits for nothing, and the date written over the map is its own
                const ends = drawn ? [F.i, F.mfz && F.mfz.b].filter(Boolean) : [];
                const say = (t, how) => new Date(t - 1).toLocaleDateString("en-GB", { timeZone: "America/New_York", year: "numeric", month: "long", ...how });   // the candle that ended then, as nyDate(t - 1) names it
                return { words: out.join("\\n"), shows: ends.flatMap(t => [say(t, { day: "numeric" }), say(t)]) }; }""")
            if now == was:
                break
            if time.time() > until:
                raise RuntimeError("the page's words did not stand still for a picture in %d s" % secs)
            was, shot = now, self.page.screenshot()
        fault = FAULTS.search(now["words"])
        if fault:
            raise RuntimeError("the page says %r: no picture is made" % now["words"][max(0, fault.start() - 60):fault.end() + 60])
        return shot, now["shows"]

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

    def go(self, date):
        """The map's date moved to `date`, earlier or later than where it stands: the slider's handle dragged there, then the step buttons for the
        candles a pixel of the slider is too wide for. Where a candle stands on the slider is the page's own word, and so is the date arrived at.
        No date on the way is looked at: each is a whole new picture in the file, and none is there to be read."""
        b = self.page.locator("#slider").bounding_box()
        y, x0, wide = b["y"] + b["height"] / 2, b["x"] + 8, b["width"] - 16
        now, there, slot = self.page.evaluate("""d => { const s = $("slider"), at = k => (k - s.min) / (s.max - s.min), k = paneSlots("map").ends.findLastIndex(t => nyLabel(t).slice(0, 10) <= d);
            return [at(+s.value), at(k), k]; }""", date)
        self.to(x0 + wide * now, y)
        self.page.mouse.down()
        self.look(BEAT * 2, pressed=True)
        self.at = (x0 + wide * there, y)
        self.page.mouse.move(*self.at)
        self.page.mouse.up()
        self.quiet()
        off = slot - self.page.evaluate("() => paneCur('map')")
        for _ in range(abs(off)):
            self.page.locator("#fwd" if off > 0 else "#back").click()
        self.quiet()
        self.stands(date)

    def stands(self, date):
        """The map stands at `date` by the page's own word, or the scene is not made."""
        if self.date() != date:
            raise Lacks("the map was asked to stand at %s and stands at %s" % (date, self.date()))

    def forward(self, candles=1):
        """The map's date stepped forward by its button, each step waited for."""
        for _ in range(candles):
            self.page.locator("#fwd").click()
            self.quiet()

    def walk(self, date, candles, ms):
        """The map's date stepped forward to `date`, a look after every so many candles."""
        self.over("#fwd")
        while self.date() < date:
            self.forward(candles)
            self.look(ms)
        self.stands(date)

    def pane(self, name, onto, x, y):
        """A pane moved by its tab: dropped at a place of another (`onto`), x and y across and down it from 0 to 1 - an edge puts it beside."""
        tab, b = self.page.locator('.dtab:has-text("%s")' % name).bounding_box(), self.page.locator(onto).bounding_box()
        self.drag(tab["x"] + 20, tab["y"] + 8, b["x"] + b["width"] * x, b["y"] + b["height"] * y)

    def fold(self):
        """Each open pane's controls folded to their first row, the pictures get the room - or, folded, opened again: the page's one press for both."""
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
        im = Image.open(io.BytesIO(self.picture()[0])).convert("RGB")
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
    """The S&P 500 as a map, asked four questions of a market, two simple and two that use the groups the stocks' own movement forms. In the last two
    every stock has the same room: the measure sets no box's size."""
    h.choose("#colorOffset", "\u22121 candles")
    h.go("2025-04-03")                                     # a candle's date here is the moment it ended: the candle of 2 April
    h.film = Film()                                        # it opens on the date its first line names
    h.film.say("What did the market do, candle by candle?", "April 2025  \u00b7  grouped by sector  \u00b7  size: market value  \u00b7  colour: return over 1 candle")
    h.look(HOLD)
    h.walk("2025-04-10", 1, 750)
    h.look(500)
    h.film.say("And over a longer stretch?", "the same date  \u00b7  colour: return over 5 candles, then 21, then 252")
    for n in (5, 21, 252):
        h.choose("#colorOffset", "\u2212%d candles" % n, 1000)
    h.film.say("Which groups moved, and was it the risky ones?", "groups: stocks that moved together  \u00b7  highest beta at the left  \u00b7  colour: return over 5 candles, then 1")
    h.choose("#mapGroup", "all clusters", 500)
    h.choose("#cmWindow", "all history")
    h.choose("#measureAs", "equal", 500)
    h.choose("#sizeMetric", "Beta vs SPY")
    h.choose("#tileWindow", "\u2212252 candles")           # beta over many candles: the last one hardly changes it, so the order is not made by what the colour shows
    h.choose("#cluOrder", "measure", 500)
    h.choose("#colorOffset", "\u22125 candles", 1100)
    h.choose("#colorOffset", "\u22121 candles")
    h.fold()
    h.go("2025-04-04")
    h.look(1100)
    h.walk("2025-04-05", 1, 900)
    h.walk("2025-04-10", 3, 1300)                         # to the rebound: the two candles between are in the first part
    h.go("2025-01-28")                                     # the candle of 27 January: one corner of the map falls, most of the rest rises
    h.look(1600)
    h.fold()
    h.go("2020-02-20")
    h.film.say("Groups fixed at one date: how did each fare after it?", "groups as of 19 February 2020  \u00b7  colour: each group's return since then")
    h.look(500)
    h.choose("#clusterTile", "tile only, solid colour", 500)
    h.choose("#cluOrder", "clustering order")              # a group keeps its place while the date moves; by the measure it would move with its beta
    h.choose("#sizeMetric", "Market cap", 400)             # nothing here reads the measure: one without a window, so the map's date is one date
    h.press("label:has(#mapFreeze)", 500)
    h.choose("#colorOffset", "since", 700)
    h.fold()
    h.look(400)
    h.walk("2020-08-29", 7, 260)
    h.look(END)
    h.film.write("map.gif")


def rule(h):
    """The README's second rule, made in the editor on one stock's chart, and its test."""
    pg = h.page
    h.chart("AAPL", "3M")
    for what, n in (("SMA", 20), ("SMA", 50), ("SMA", 200), ("RSI", 14), ("ATR", 14)):
        h.add(what, n)
    h.choose("#indType", "buy / sell rules")
    h.film = Film()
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
    h.film = Film()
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


SCENES = {"overview": overview, "map": market, "clusters": clusters, "rule": rule, "universe": universe, "figures": figures, "events": events}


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
