"""THE CALENDAR OWNS THE DAY - THE READERS UNDER A HAND CALENDAR (2026-12-15, the trading day's step 1).

Every reader that names the trading day of a moment asks the calendar (exchange_time: label_at, begun_by, latest_traded_label, parts_at,
Calendar.session_of), never a clock's date of the moment. Under the calendar of today a day is its whole New York date, so a reader
left on the clock's date answers the same and nothing shows it. This rig puts the readers under a HAND CALENDAR shaped as the exchanges'
days have been since 2026-12-06 - a day from 21:00 New York the evening before to 20:00 on its date, the hour between in no day - over a
hand week that holds a Sunday evening (Monday's start), and asserts each reader's day is the calendar's: a reader still on the clock puts
Sunday evening in Sunday, a day that does not exist, and fails here by name.

The hand calendar is the process's calendar for the run (Calendar.xnys answers it), the data folders are the rig's own (nothing of the
machine is read or written), and the readers' own asks of the store or the vendor are stood in for where they would leave the process.

  python app/day_rig.py
"""
import os
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT / "library"))

import scratch                                            # noqa: E402  the rig's world is scratch: it ends with the process

WORLD = Path(scratch.folder(prefix="orchard-day-rig-"))
os.environ["ORCHARD_LOCAL"] = str(WORLD)                 # the rig's own world, before any library module reads where the data lives
os.environ["ORCHARD_STATE"] = str(WORLD / "state")
os.environ["ORCHARD_KEPT"] = str(WORLD / "kept")

import env                                               # noqa: E402,F401  before any native library (env.py)
import exchange_time as XT                                # noqa: E402


def _rig_hand_calendar():
    """The exchanges' days since 2026-12-06, by hand, over two weeks: (label, start 21:00 the evening before - a Monday's on the Sunday -,
    open 09:30, close 16:00, end 20:00)."""
    rows = []
    for eve, d in (("2026-12-06", "2026-12-07"), ("2026-12-07", "2026-12-08"), ("2026-12-08", "2026-12-09"), ("2026-12-09", "2026-12-10"),
                   ("2026-12-10", "2026-12-11"), ("2026-12-13", "2026-12-14"), ("2026-12-14", "2026-12-15"), ("2026-12-15", "2026-12-16")):
        rows.append((d, XT.et(eve, "21:00"), XT.et(d, "09:30"), XT.et(d, "16:00"), XT.et(d, "20:00")))
    return XT.Calendar(rows)


def _selftest():
    fails = []

    def chk(reader, got, want):
        ok = got == want
        if not ok:
            fails.append(reader)
        print(("PASS " if ok else "FAIL "), reader, "- the calendar's day %r, the reader's %r" % (want, got))

    cal = _rig_hand_calendar()
    was_cal, was_now = list(XT._XNYS), XT.now
    XT._XNYS[:] = [cal]                                            # the process's calendar is the hand one: every reader asking Calendar.xnys() reads it
    sun_eve, mon_eve, mon_pause = XT.et("2026-12-13", "22:00"), XT.et("2026-12-14", "22:00"), XT.et("2026-12-14", "20:30")
    fine = XT.size_named(1, "minute")                              # the size the feed is asked at (any size: the day is the reader's question)
    try:
        import candles_archive as arc
        import candle_store as cs
        import ingest

        # ingest.live_tail and live_market: the trading day the feed's reach lies in, as the feed and the store name it
        XT.now = lambda: XT.moment(sun_eve + arc.FEED_DELAY)       # the feed's reach on Sunday 22:00: Monday's day, before its open
        asked = []
        was_asked, was_state = ingest._asked, cs.market_state
        ingest._asked = lambda size, scope, label, cal_, fetch, lay: asked.append(label)   # the vendor is never asked: the label it would be asked for is kept

        class Held:                                                # the market's held days, asked whether it holds the label: it says yes, so nothing is asked
            def __contains__(self, label):
                asked.append(label)
                return True
        cs.market_state = lambda size: {"held": Held()}
        try:
            ingest.live_tail(fine, "T", cal)
            ingest.live_market(fine, cal)
        finally:
            ingest._asked, cs.market_state = was_asked, was_state
        chk("ingest.live_tail: the day the feed's reach lies in at Sunday 22:00", asked[:1], ["2026-12-14"])
        chk("ingest.live_market: the day the feed's reach lies in at Sunday 22:00", asked[1:], ["2026-12-14"])

        # dataset_query._names: a security's labels and splits as the calendar's days
        import dataset_query as dq
        mon = cal.parts("2026-12-14")
        nm = dq._names([["T", mon[0], mon[3]]], [[mon[0], 2.0]])
        chk("dataset_query._names: a ticker's stretch over Monday and a split at Monday's start", (nm["labels"], nm["splits"]), ([["T", "2026-12-14", "2026-12-14"]], [["2026-12-14", 2.0]]))

        # dataset_meta._reaction_anchor: the trading day a release lies in, and whether it came after that day's close
        import dataset_meta as dm
        utc = lambda t: XT.moment(t).astimezone(XT.dt.timezone.utc).isoformat().replace("+00:00", "Z")
        chk("dataset_meta._reaction_anchor: a release on Sunday 22:00 (Monday's day, before its open)", dm._reaction_anchor({"acc": utc(sun_eve)}), ("2026-12-14", False))
        chk("dataset_meta._reaction_anchor: a release on Monday 22:00 (Tuesday's day, before its open)", dm._reaction_anchor({"acc": utc(mon_eve)}), ("2026-12-15", False))
        chk("dataset_meta._reaction_anchor: a release on Monday 20:30 (the pause: no day - Monday's, after its close)", dm._reaction_anchor({"acc": utc(mon_pause)}), ("2026-12-14", True))

        # candles.days_for: no candle exists after the trading day begun by now
        import candles
        XT.now = lambda: XT.moment(sun_eve)
        _k0, k1 = candles.days_for(cal, fine, cal.parts("2026-12-11")[0], None)
        chk("candles.days_for: the last day read on Sunday 22:00 (the day begun by now)", cal.dates[k1], "2026-12-14")

        # refresh.reach: the newest session the panes show is bounded by the day the market last traded in
        import refresh
        st = {"expected": 0, "present": 0, "missing": [], "tail": [], "through": "2026-12-11", "target": "2026-12-11",
              "reply": {"session": "2026-12-14", "asked": "2026-12-13T22:00:00"}}
        sh = refresh.reach(store=st, world_through="2026-12-11").get("shows") or {}
        chk("refresh.reach: what the panes show on Sunday 22:00 with Monday's reply held (the day traded in at now)", sh.get("session"), "2026-12-14")
    finally:
        XT._XNYS[:] = was_cal
        XT.now = was_now
    print("RESULT:", "ALL PASS" if not fails else "FAILURES: " + " | ".join(fails))
    return not fails


if __name__ == "__main__":
    sys.exit(0 if _selftest() else 1)
