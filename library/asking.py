"""WHETHER THE WORK UNDER WAY MAY ASK FOR WHAT IS NOT HELD. Most reads are answered from what this machine holds; a few, met deep inside a
read, go on to ask for more - the vendor for a name's candles, the filings service for its quarters, the refresh for a file or a cube - and
what comes back is kept where the world is built from. Whether a read may do that is a fact of who asked it (app/serve.py: this computer's
own asks may, a device's may not), and is known only at the door; the places that ask are far below it, on whatever thread the work was
handed to. So the fact travels with the work, and every place that asks for more reads it here, and nowhere else:

  candles._held         a name's sessions the archive lacks          not asked: a read that can say what it lacks is served what is held and
                                                                     says the rest (candles.unread_noted(in_part=True)); any other stops, NotRead
  candles._live         a name's session under way                   not asked: served as far as it was read, the reach said where a read notes it
  edgar_fin.ensure_quarters   a filer's quarters                     the record held, however old; none held: NotRead
  candle_store.want_file, world.want   a file, a cube for the refresh to make     not wanted

Work is free to ask unless it is said otherwise: the refresh, the books and every program of this machine state nothing.

  allowed()             may the work under way ask for more
  with within(may):     the work inside may, or may not
  carried(fn)           fn, run on whatever thread, under what its maker is under here (a thread begins with no context of its own)
  NotRead(what)         what was not held, in words a pane shows; a making that ends so is made again by an asker who may ask (kept.one,
                        strategy._shared_run), so a device's ask never leaves its refusal to this computer's

Run: python asking.py (rigs)."""
import contextlib
import contextvars
import threading
import env  # noqa: E402,F401                        # where this process stands: where its starter named it, else a session's own (env.stand_as)

_MAY = contextvars.ContextVar("asking.may", default=True)
NOT_YET = "not read on the desktop yet"                # the one sentence end a device reads where nothing is held


class NotRead(ValueError):
    """WHAT A READ NEEDS IS NOT HELD, AND THIS ASK MAY NOT ASK FOR IT: `what` in words, as the pane that asked shows it."""

    def __init__(self, what):
        super().__init__("%s: %s" % (what, NOT_YET))


def allowed():
    return _MAY.get()


@contextlib.contextmanager
def within(may):
    """The work inside may ask for more (`may`), or may not - never more than what it is inside of may."""
    tok = _MAY.set(bool(may) and _MAY.get())
    try:
        yield
    finally:
        _MAY.reset(tok)


def carried(fn):
    """`fn` as work handed to another thread: it runs there under what is allowed here, now."""
    may = allowed()

    def run(*a, **k):
        with within(may):
            return fn(*a, **k)
    return run


def _selftest():
    fails = []

    def chk(name, cond, note=""):
        print(("PASS  " if cond else "FAIL  ") + name + ("" if cond else "  " + str(note)))
        if not cond:
            fails.append(name)
    got = {}

    def on_thread(name, fn):
        t = threading.Thread(target=fn)
        t.start()
        t.join()
        return got.get(name)
    with within(False):
        inside = allowed()
        with within(True):
            nested = allowed()
        handed = on_thread("handed", carried(lambda: got.__setitem__("handed", allowed())))
        bare = on_thread("bare", lambda: got.__setitem__("bare", allowed()))
    chk("WHAT IS ALLOWED TRAVELS WITH THE WORK: inside a read that may not ask nothing may, whatever a layer below says of itself; handed to a thread it stays so; outside it the work is free again",
        (inside, nested, handed, allowed()) == (False, False, False, True), (inside, nested, handed, allowed()))
    chk("...and only what is handed on carries it: a bare thread begins free, which is why every hand-over of a read's work goes through carried", bare is True, bare)
    chk("WHAT IS NOT HELD IS SAID IN WORDS, a ValueError as every refusal is", isinstance(NotRead("A's filings"), ValueError) and str(NotRead("A's filings")) == "A's filings: " + NOT_YET, str(NotRead("A's filings")))
    print("RESULT: " + ("ALL PASS" if not fails else "%d FAIL" % len(fails)))
    return not fails


if __name__ == "__main__":
    import sys
    sys.exit(0 if _selftest() else 1)
