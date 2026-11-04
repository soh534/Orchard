"""THE S&P 500 SET THE LIST NAMES (2026-11-04, found on SATS: EchoStar's ticker went to a stranger's preferred and the set went with the ticker).

WHAT MEMBERSHIP IS IN THE WORLD: a fact about a security at a moment. The list spells it with a ticker, and a ticker means something only at the moment of the row that wrote it: Meta joined
as FB, DOC was Physicians Realty until Healthpeak took it, and SATS is EchoStar on 2026-03-23 and a preferred of Strive's from October. So nothing here keeps a set of tickers. Every row is
resolved to its security at its own moment, and the walk runs over securities: the constituents' rows at the moment the page's revision was written, an added ticker to who carried it at
the row's moment, a removed one to who carried it last before. A change takes effect at the start of the trading day its row names (the index's own convention), never a moment before it. A row
dated after the revision's moment is an announced change the constituents do not hold yet: it is read the same way. A row that resolves to nothing is listed, never guessed.

THE LIST is the public tables as they said it (index_list.py, read by the refresh) and, beside them, the one hand-kept part: library/data/sp500_list_successions.csv, a security continuing a place under a
new record (a rename the ledger cut at a new id, a holding company's reorganization), each with its source, which the walk reads as the place passing.
"""
import env                                               # before any native library: OpenBLAS reads its thread count as it loads (env.py)
import csv
from bisect import bisect_left, bisect_right
from collections import defaultdict

import exchange_time as XT
import index_list
from paths import DATA

SUCCESSIONS = DATA / "sp500_list_successions.csv"
_CACHE = {}


def successions(path=None):
    """The curated successions as rows of the list: [(label, "succeeded", ticker, name, of, of_name)]. Every row states what it succeeds and its source, or the file is refused."""
    out = []
    with open(path or SUCCESSIONS, encoding="utf-8", newline="") as f:
        for on, ticker, name, of, of_name, source in list(csv.reader(f))[1:]:
            if not (on and ticker and of and source):
                raise ValueError("%s: a bad row: %s" % (SUCCESSIONS.name, [on, ticker, name, of, of_name, source]))
            out.append((on, "succeeded", index_list.norm(ticker), name or None, index_list.norm(of), of_name or None))
    return out


def _load():
    """The list as it stands: the public tables' newest replies and the successions."""
    got = index_list.read()
    key = (got["written"], len(got["changes"]))
    if _CACHE.get("key") != key:
        _CACHE.update(key=key, listing={"written": got["written"], "members": got["members"], "changes": sorted(got["changes"] + successions(), key=lambda c: c[0])})
    return _CACHE["listing"]


def members_frame():
    """The constituents' table (Symbol / Security / GICS Sector / CIK ...): the ONE accessor, the rows as the page wrote them."""
    return _load()["members"]


def universe(start="2018-01-01"):
    """Every ticker the list names from `start` on: its constituents and every later change's. Tickers for the edges that are keyed by them (a filing's lookup); who was a member when is set_over."""
    c = _load()
    out = set(c["members"]["sym"])
    for on, _kind, ticker, _name, of, _of_name in c["changes"]:
        if on >= start:
            out |= {t for t in (ticker, of) if t}
    return sorted(out)


def _holder_at(spans, t):
    """Who carried a ticker at the moment t: spans [(first moment, last moment, id)] in time order."""
    i = bisect_right([s[0] for s in spans], t) - 1
    return spans[i][2] if i >= 0 and spans[i][1] >= t else None


def _added(spans, t):
    """Who an added ticker means: who carried it at the row's moment, else the first to carry it after (a join effective before the name's first candle). The list named it for that one."""
    held = _holder_at(spans, t)
    if held:
        return held
    i = bisect_left([s[0] for s in spans], t)
    return spans[i][2] if i < len(spans) else None


def _removed(spans, t):
    """Who a removed ticker means: the last to carry it before the row's moment (its shares may have stopped trading before their removal)."""
    i = bisect_left([s[0] for s in spans], t) - 1
    return spans[i][2] if i >= 0 else None


def set_over(carried, cal, listing=None, number_of=None):
    """THE SET, SECURITY BY SECURITY: carried {ticker: [(first moment, last moment, id)]} -> {"runs": {id: [(first moment, last moment or None while it holds its place)]}, "written": {id: its constituents' row},
    "unresolved": [what a row said that names no security], "unheld": [{"on", "list": the list's own count there, "set": the set's}] wherever the two differ, "other_number": [a constituent whose company number is not the
    record's]}. `listing` is a list as _load gives it (the store's by default); number_of {id: the ledger's company number}. THE LIST'S OWN COUNT is arithmetic over its rows, with no ticker in it: the constituents' rows, one
    less for each add undone, one more for each removal undone, a succession neither. THE OTHER NUMBER is a report: a revision written after a ticker moved names the ticker's new holder, the page's own error; the number sticks
    to tickers too, so it cannot decide, it only says."""
    c = listing or _load()
    spans = {t: sorted(v) for t, v in carried.items()}
    first = min(s[0][0] for s in spans.values())
    moments = dict(zip([ch[0] for ch in c["changes"]], [a for a, _b in XT.stretches(cal, [(ch[0], ch[0]) for ch in c["changes"]])]))
    unresolved = []
    other_number = []
    written = {}
    for row in c["members"].itertuples():
        rid = _removed(spans.get(row.sym, ()), c["written"] + 1)      # who carried it at the moment the revision was written, the last to if its shares have stopped
        if rid is None:
            unresolved.append({"row": "a constituent", "ticker": row.sym, "name": row.Security})
        else:
            written[rid] = row
            said, has = str(row.CIK).lstrip("0"), str((number_of or {}).get(rid) or "").lstrip("0")
            if said and has and said != has:
                other_number.append({"ticker": row.sym, "name": row.Security, "id": rid, "the list's": said, "the record's": has})
    def joins(ch, t):
        return _added(spans.get(ch[2], ()), t) if ch[1] != "removed" else None

    def leaves(ch, t):
        return _removed(spans.get(ch[4] if ch[1] == "succeeded" else ch[2], ()), t) if ch[1] != "added" else None
    last_set = set(written)
    for ch in c["changes"]:                                           # an announced change, dated after the list's own moment: the set after it is where the walk back begins
        if moments[ch[0]] > c["written"]:
            last_set -= {leaves(ch, moments[ch[0]])}
            last_set |= {joins(ch, moments[ch[0]])} - {None}
    until = {rid: None for rid in last_set}                           # walking back: a security in the set, and the last moment it holds its place
    runs = defaultdict(list)
    at_moment = defaultdict(list)
    for ch in c["changes"]:
        if moments[ch[0]] > first:                                    # a change at or before the first moment of the data moves nothing the data holds
            at_moment[moments[ch[0]]].append(ch)
    for t in sorted(at_moment, reverse=True):
        leaving = []
        for ch in at_moment[t]:
            on, kind, ticker, name, of, _of_name = ch
            a, r = joins(ch, t), leaves(ch, t)
            if kind != "removed" and a is None:
                unresolved.append({"row": kind, "on": on, "ticker": ticker, "name": name})
            if kind != "added" and r is None:
                unresolved.append({"row": kind, "on": on, "ticker": of or ticker, "name": name})
            if a is not None and a == r:                              # one security on both sides of a succession: the ledger holds it as one, and it held its place
                continue
            if a is not None:
                if a in until:
                    runs[a].append((t, until.pop(a)))
                else:
                    unresolved.append({"row": kind + " but not in the set after it", "on": on, "ticker": ticker, "name": name, "id": a})
            if r is not None:
                leaving.append((r, on, of or ticker, name))
        for r, on, was, name in leaving:
            if r in until:
                unresolved.append({"row": "left but in the set before it", "on": on, "ticker": was, "name": name, "id": r})
            else:
                until[r] = t - 1
    for rid, end in until.items():
        runs[rid].append((first, end))
    runs = {rid: sorted(v, key=lambda x: x[0]) for rid, v in runs.items()}
    list_count = {}
    n = len(c["members"]) + sum({"added": 1, "removed": -1, "succeeded": 0}[ch[1]] for ch in c["changes"] if moments[ch[0]] > c["written"])
    for t in sorted(at_moment, reverse=True):
        list_count[(at_moment[t][0][0], t)] = n                       # the count from this change's moment on
        n += sum({"added": -1, "removed": 1, "succeeded": 0}[ch[1]] for ch in at_moment[t])
    list_count[("the data's first moment", first)] = n
    unheld = []
    for (on, t), want in sorted(list_count.items(), key=lambda kv: kv[0][1]):
        got = sum(1 for v in runs.values() for a, b in v if a <= t and (b is None or t <= b))
        if got != want:
            unheld.append({"on": on, "list": want, "set": got})
    return {"runs": runs, "written": written, "unresolved": unresolved, "unheld": unheld, "other_number": other_number}


def _selftest():
    import pathlib
    import tempfile
    fails = []

    def chk(name, cond, got=""):
        print(("PASS  " if cond else "FAIL  ") + name + ("" if cond else "  got " + str(got)))
        if not cond:
            fails.append(name)
    import pandas as pd
    cal = XT.Calendar.xnys()
    members = pd.DataFrame([("SATS", "EchoStar", 1415404), ("FISV", "Fiserv", 798354), ("META", "Meta", 1326801), ("DOC", "Healthpeak", 765880), ("COR", "Cencora", 1140859), ("BNY", "BNY Mellon", 1390777), ("AAA", "Stays", 1), ("BRK-B", "Berkshire", 1067983),
                            ("NEW", "New Co", 3), ("NEW2", "Joined early", 4), ("LHX", "L3Harris", 5), ("ONE", "One record", 6), ("GONE", "Nobody holds this", 2)], columns=["sym", "Security", "CIK"])
    C_ = lambda on, kind, t, of=None: (on, kind, t, t, of, of)
    L = {"written": XT.stretch(cal, "2026-06-22", "2026-06-22")[0], "members": members, "changes": sorted([C_("2026-03-23", "added", "SATS"), C_("2026-03-23", "removed", "OLD"), C_("2013-12-23", "added", "FB"), C_("2013-12-23", "removed", "TER"), C_("2020-06-01", "added", "NEW"), C_("2020-06-01", "removed", "LEFT"),
                                                                                     C_("2020-06-01", "added", "AAB"), C_("2020-06-01", "removed", "LEFT2"), C_("2021-03-01", "added", "NEW2"), C_("2021-04-01", "removed", "AAB"), C_("2026-06-30", "added", "ANN"), C_("2026-06-30", "removed", "AAA"),
                                                                                     C_("2022-06-09", "succeeded", "LHX", "HRS"), C_("2023-01-03", "succeeded", "ONE", "ONE")], key=lambda c: c[0])}

    def carry(*rows):
        return [(*XT.stretch(cal, a, b), rid) for a, b, rid in rows]
    carried = {
        "SATS": carry(("2018-01-02", "2026-06-23", "EchoStar"), ("2026-10-20", "2026-11-02", "Strive")), "ECHO": carry(("2026-06-24", "2026-11-02", "EchoStar")),
        "FISV": carry(("2018-01-02", "2023-06-06", "Fiserv"), ("2025-11-11", "2026-11-02", "Fiserv")), "FI": carry(("2023-06-07", "2025-11-10", "Fiserv")),
        "FB": carry(("2018-01-02", "2022-06-08", "Meta")), "META": carry(("2021-06-30", "2022-01-28", "Roundhill"), ("2022-06-09", "2026-11-02", "Meta")),
        "DOC": carry(("2018-01-02", "2024-03-01", "Physicians"), ("2024-03-04", "2026-11-02", "Healthpeak")), "PEAK": carry(("2019-11-05", "2024-03-01", "Healthpeak")),
        "COR": carry(("2018-01-02", "2021-12-28", "CoreSite"), ("2023-08-30", "2026-11-02", "Cencora")), "ABC": carry(("2018-01-02", "2023-08-29", "Cencora")),
        "BNY": carry(("2018-01-02", "2026-02-06", "MuniTrust"), ("2026-05-21", "2026-11-02", "BK")), "BK": carry(("2018-01-02", "2026-05-20", "BK")),
        "AAA": carry(("2018-01-02", "2026-11-02", "AAA")), "BRK-B": carry(("2018-01-02", "2026-11-02", "Berkshire")),
        "OLD": carry(("2018-01-02", "2026-03-20", "Old")), "NEW": carry(("2020-06-01", "2026-11-02", "New")), "LEFT": carry(("2018-01-02", "2020-05-20", "Left")), "LEFT2": carry(("2018-01-02", "2020-06-01", "Left2")), "AAB": carry(("2018-01-02", "2021-04-01", "AAB")),
        "NEW2": carry(("2021-03-02", "2026-11-02", "New2")), "ANN": carry(("2018-01-02", "2026-11-02", "Ann")),
        "HRS": carry(("2018-01-02", "2022-06-08", "Harris")), "LHX": carry(("2022-06-09", "2026-11-02", "L3H")), "ONE": carry(("2018-01-02", "2026-11-02", "One")),
    }
    out = set_over(carried, cal, L, {"EchoStar": "0001415404", "Healthpeak": "0001574540", "AAA": None})
    runs = out["runs"]
    chk("THE OTHER NUMBER IS A REPORT: a constituent whose company number is not the record's is named and keeps its place; leading zeros and an unknown number say nothing", [(u["ticker"], u["the list's"], u["the record's"]) for u in out["other_number"]] == [("DOC", "765880", "1574540")] and "Healthpeak" in runs, out["other_number"])
    with tempfile.TemporaryDirectory() as td:
        f_ = pathlib.Path(td) / "s.csv"
        f_.write_text("date,ticker,name,of,of_name,source\n2019-07-01,LHX,L3Harris,HRS,Harris,a source\n", encoding="utf-8")
        got_ = successions(f_)
        f_.write_text("date,ticker,name,of,of_name,source\n2019-07-01,LHX,L3Harris,HRS,Harris,\n", encoding="utf-8")
        try:
            successions(f_)
            no_source = False
        except ValueError:
            no_source = True
    chk("the successions: a row of the list's own kind, and a row with no source refused", got_ == [("2019-07-01", "succeeded", "LHX", "L3Harris", "HRS", "Harris")] and no_source, got_)
    real_ = successions()
    chk("the shipped successions all read, each its own place", real_ and len({(r[0], r[2]) for r in real_}) == len(real_), real_[:2])

    def t_of(on):
        return XT.stretch(cal, on, on)[0]

    def held(rid, on):
        return any(a <= t_of(on) and (b is None or t_of(on) <= b) for a, b in runs.get(rid, ()))

    def whole(rid):
        return len(runs.get(rid, ())) == 1 and runs[rid][0][1] is None and held(rid, "2018-01-02")

    def count(on):
        return sum(1 for v in runs.values() for a, b in v if a <= t_of(on) and (b is None or t_of(on) <= b))
    chk("THE SATS ROW, ITS OWN MOMENT: EchoStar is in from the start of the row's trading day and not a moment before it", runs["EchoStar"] == [(t_of("2026-03-23"), None)] and not held("EchoStar", "2026-03-20"), runs.get("EchoStar"))
    chk("...and stays EchoStar through its rename to ECHO, to the end; Strive's preferred, the ticker's next holder, is never in", held("EchoStar", "2026-06-24") and held("EchoStar", "2026-11-02") and "Strive" not in runs, runs.get("EchoStar"))
    chk("THE FISV ROW: Fiserv holds its place through its FI months, one run", whole("Fiserv"), runs.get("Fiserv"))
    chk("Meta is in from the first moment, as FB, before the list's own ticker for it was its; the Roundhill ETF that held META then is never in", whole("Meta") and "Roundhill" not in runs, runs)
    chk("the members' rows are read at the list's own moment: Healthpeak not Physicians, Cencora not CoreSite, BNY Mellon not the muni trust", all(whole(k) for k in ("Healthpeak", "Cencora", "BK")) and not {"Physicians", "CoreSite", "MuniTrust"} & set(runs), runs)
    chk("AN ANNOUNCED CHANGE, a row dated after the list's own moment and not in its members' rows, takes effect at its own moment, the same as any", runs["Ann"] == [(t_of("2026-06-30"), None)] and runs["AAA"][0][1] == t_of("2026-06-30") - 1 and not held("Ann", "2026-06-29") and held("AAA", "2026-06-29"), runs)
    chk("A SUCCESSION: the place passes at the row's moment from the record that ended to the one that goes on, no moment unheld, the count unchanged", runs["L3H"] == [(t_of("2022-06-09"), None)] and runs["Harris"][-1][1] == t_of("2022-06-09") - 1, runs)
    chk("...and a succession whose two sides the ledger already holds as one record moves nothing (the rule stands when the ledger joins them)", whole("One"), runs.get("One"))
    chk("a dotted ticker on the list is the dash form the records carry", whole("Berkshire"), runs.get("Berkshire"))
    chk("a removed ticker is who carried it last before the row, though its shares stopped earlier: in until the moment before the row's", runs["Left"] == [(XT.stretch(cal, "2018-01-02", "2018-01-02")[0], t_of("2020-06-01") - 1)], runs.get("Left"))
    chk("several rows on one date all take effect together, whatever order they are read in", runs["New"] == [(t_of("2020-06-01"), None)] and runs["AAB"] == [(t_of("2020-06-01"), t_of("2021-04-01") - 1)] and held("Left2", "2020-05-29") and not held("Left2", "2020-06-01"), runs)
    chk("an added ticker with no carrier at the row's moment is the first to carry it after", runs["New2"] == [(t_of("2021-03-01"), None)], runs.get("New2"))
    chk("a row that resolves to nothing is listed, never guessed: GONE", [u["ticker"] for u in out["unresolved"] if u["row"] == "a constituent"] == ["GONE"], out["unresolved"])
    chk("a change before the first moment of the data is outside the walk: FB's own row of 2013 moves nothing", not [u for u in out["unresolved"] if u.get("on", "9") < "2018-01-02"] and held("Meta", "2018-01-02"), out["unresolved"])
    want = {"2018-01-02": 12, "2020-05-29": 12, "2020-06-01": 12, "2021-02-26": 12, "2021-03-01": 13, "2021-03-31": 13, "2021-04-01": 12, "2022-06-08": 12, "2022-06-09": 12, "2026-03-20": 12, "2026-03-23": 12, "2026-06-29": 12, "2026-06-30": 12, "2026-11-02": 12}
    chk("the count at each moment is a replay of the rows by hand: the twelve members that resolve, NEW2 joining before AAB leaves, the swaps of 2020 and 2026 changing nothing", all(count(d) == n for d, n in want.items()), {d: count(d) for d in want})
    chk("THE LIST'S OWN COUNT against the set's, at every change, with no ticker in the arithmetic: short by one all along, for GONE, the one row that resolves to nothing", out["unheld"] and all(u["list"] == u["set"] + 1 for u in out["unheld"]), out["unheld"])
    chk("the members' rows come back by the security, for the facts each row carries", out["written"]["Healthpeak"].Security == "Healthpeak" and out["written"]["EchoStar"].sym == "SATS", list(out["written"]))
    print("sp500_universe selftest: " + ("PASS" if not fails else "FAIL %d" % len(fails)))
    return not fails


if __name__ == "__main__":
    import sys
    if "--selftest" in sys.argv:
        sys.exit(0 if _selftest() else 1)
    print(f"the list: {len(members_frame())} constituents; the tickers it names from 2018: {len(universe())}")
