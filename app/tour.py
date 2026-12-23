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

  python app/tour.py --film            every scene
  python app/tour.py --film <scene>    one of them: overview, map, rule, universe, figures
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
VIEW = {"width": 1600, "height": 1000}                    # the suite's
FILM = (1200, 750)                                        # a moving picture's size: the view at three quarters
COLOURS = 128                                             # a moving picture's palette, one for all its frames, so a part that did not change costs nothing
BEAT, READ, END = 60, 250, 2200                           # how long a frame stays, in ms: the pointer on its way, a change to be read, the last frame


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


class Film:
    """A moving picture being made: the frames looked at so far, each with how long it stays (ms); a look that shows nothing new lengthens the last one."""

    def __init__(self, page):
        self.page, self.frames = page, []

    def look(self, ms, at, pressed=False):
        from PIL import Image, ImageChops
        im = Image.open(io.BytesIO(self.page.screenshot())).convert("RGB")
        im = pointer(im, at, pressed).resize(FILM, Image.LANCZOS)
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
        d.ellipse((x - 19, y - 19, x + 19, y + 19), outline=(255, 209, 102), width=4)
    d.polygon([(x + a * 1.5, y + b * 1.5) for a, b in ((0, 0), (0, 17), (4, 13.5), (7, 20), (10, 18.6), (7.2, 12.4), (12.4, 12.4))], fill=(255, 255, 255), outline=(0, 0, 0), width=2)
    return im


class Hand:
    """What a person does with the page, by the mouse and the keyboard; while `film` is set, what the page shows on the way is looked at."""

    def __init__(self, page):
        self.page, self.film, self.at = page, None, (800, 520)

    def look(self, ms, pressed=False):
        if self.film:
            self.film.look(ms, self.at, pressed)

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

    def chart(self, ticker):
        """A stock's chart alone on the page, five years in the candles the page chooses for one."""
        self.dock("Chart")
        self.dock("Treemap")
        self.find(ticker)
        self.period("1Y")
        self.press("#barLockBtn")
        self.period("5Y")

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
        im = Image.open(io.BytesIO(self.quiet())).convert("RGB")
        im.save(MEDIA / name, optimize=True)
        said(name, im.size)


def said(name, size, more=""):
    print("%s: %d x %d, %.2f MB%s" % (name, size[0], size[1], (MEDIA / name).stat().st_size / 1e6, ", " + more if more else ""), flush=True)


def overview(h):
    """The market's map with a stock's chart beside it."""
    h.dock("Chart")
    tab = h.page.locator('.dtab:has-text("Chart")').bounding_box()
    pane = h.page.locator("#mappane").bounding_box()
    h.drag(tab["x"] + 20, tab["y"] + 8, pane["x"] + pane["width"] - 40, pane["y"] + pane["height"] / 2)
    h.find("NVDA")
    h.period("1Y")
    for what, n in (("SMA", 20), ("SMA", 50), ("RSI", 14)):
        h.add(what, n)
    for f in h.page.locator(".dfold").all():               # each pane folded to its first row of controls: the pictures get the room
        b = f.bounding_box()
        h.to(b["x"] + b["width"] / 2, b["y"] + b["height"] / 2)
        h.page.mouse.click(*h.at)
        h.quiet()
    b = h.page.locator("#map").bounding_box()
    h.to(b["x"] + 60, b["y"] + 60)                         # over the map and off it: the words the drag's drop left under the mouse go
    h.still("overview.png")


def market(h):
    """The S&P 500 as a map through the spring of 2020, then by which stocks moved together."""
    pg = h.page

    def date():
        return pg.locator("#date").inner_text()[:10]
    h.film = Film(pg)
    h.look(900)
    b = pg.locator("#slider").bounding_box()
    y, x, end = b["y"] + b["height"] / 2, b["x"] + b["width"] - 8, b["x"] + 8 + (b["width"] - 16) * 0.24
    h.to(x, y)
    pg.mouse.down()
    n = 5
    for i in range(1, n + 1):
        h.at = (x + (end - x) * i / n, y)
        pg.mouse.move(*h.at)
        h.quiet()
        h.look(BEAT * 2, pressed=True)
    while date() > "2020-02-21":
        h.at = (h.at[0] - 1, y)
        pg.mouse.move(*h.at)
        h.quiet()
    pg.mouse.up()
    h.look(READ)
    h.over("#fwd")
    while date() < "2020-04-24":                           # a frame every third candle: the eye follows the colours, the file stays small
        for _ in range(3):
            pg.mouse.down()
            pg.mouse.up()
            h.quiet()
        h.look(300)
    h.look(700)
    h.choose("#mapGroup", "all clusters", END)
    h.film.write("map.gif")


def rule(h):
    """The README's second rule, made in the editor on one stock's chart, and its test."""
    pg = h.page
    h.chart("AAPL")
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
    h.over('#dockBar button:text-is("Strategy")')
    pg.mouse.down()
    h.look(BEAT, pressed=True)
    pg.mouse.up()
    tested(h)
    h.look(1600)
    falls(h)
    h.film.write("rule.gif")
    h.film = None
    widen(h)
    falls(h)
    h.still("test.png")


def tested(h, secs=1800):
    """The Strategy pane shows a finished test: its trades counted, and the page at rest."""
    h.page.wait_for_function("() => /Trades \\(\\d+\\)/.test(document.getElementById('tradesHdr').textContent)", timeout=secs * 1000)
    h.quiet(600)


def falls(h):
    """The Strategy pane's months scrolled past, to its list of the worst falls."""
    box, head = h.page.locator("#sideDD").bounding_box(), h.page.locator("#ddHdr").bounding_box()
    h.to(box["x"] + 200, box["y"] + 60)
    h.page.mouse.wheel(0, head["y"] - box["y"])
    h.quiet()
    h.look(END)


def widen(h):
    """The Strategy pane made wide enough for its months."""
    b = h.page.locator(".dsplit-h").first.bounding_box()
    h.drag(b["x"] + b["width"] / 2, b["y"] + b["height"] / 2, b["x"] - 130, b["y"] + b["height"] / 2)


def universe(h):
    """The README's third rule over the S&P 500's members, up to 10 at once, and its test."""
    h.chart("AAPL")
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
    box = h.page.locator('#ruleEd [data-f="slots"]')
    box.fill("10")
    box.press("Tab")
    tested(h)
    print("the test over the S&P 500 took %.0f s" % (time.time() - t0), flush=True)
    h.press('#ruleEd button[data-act="close"]')
    widen(h)
    h.still("universe.png")


def figures(h):
    """A company's quarters, from its filings."""
    h.chart("MSFT")
    h.dock("Fundamentals")
    h.page.wait_for_selector("#fundBody svg", timeout=60000)
    h.still("figures.png")


SCENES = {"overview": overview, "map": market, "rule": rule, "universe": universe, "figures": figures}


def scene(browser, port, name):
    """One scene on a page of its own: nothing of the one before is on it."""
    t0, errors = time.time(), []
    ctx = browser.new_context(viewport=VIEW, color_scheme="dark")
    pg = ctx.new_page()
    pg.set_default_timeout(60000)
    pg.on("pageerror", lambda e: errors.append(str(e)))
    pg.goto("http://127.0.0.1:%d/index.html" % port, wait_until="domcontentloaded", timeout=120000)
    pg.wait_for_function("() => typeof mapLanded === 'function' && !!window.__bootWindow && mapLanded()", timeout=120000)
    pg.evaluate("async () => { await window.__bootWindow; }")   # the layout the page opens with stands before anything is pressed
    h = Hand(pg)
    h.quiet()
    SCENES[name](h)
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
                scene(b, inst.port, name)
            b.close()
    finally:
        inst.stop()
    print("the tour: %.0f s" % (time.time() - t0), flush=True)


MODES = {"--film": {"[scene]": tuple(SCENES)}}

if __name__ == "__main__":
    _mode, _opt = modes.asked(sys.argv[1:], MODES, "app/tour.py")
    film([_opt["scene"]] if "scene" in _opt else list(SCENES))
