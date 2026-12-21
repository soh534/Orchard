"""THE S&P 500 LIST AS THE PUBLIC TABLES SAID IT (the public constituents and changes tables, read by the refresh process, each row kept with the moment it was seen).

WHAT IT IS IN THE WORLD: what a public page said at a moment. So it is a reply: kept as sent under the revision that wrote it, the archive's own law, and every row is derived from replies on every read.
A row says when a change took effect; the revision says when the page said so; the moment read says when we could know it. All three are kept.

Two pages, each with its revision: the constituents and the history of changes. A pass asks only the revision ids, and a page's body is fetched when its revision is one not yet held, so a third party's page is
read in full only when it changed, and an unchanged revision writes nothing. Parsing is strict: the columns must be these, every date must read, every row must name a ticker. A reply that does not parse is refused
loudly and kept nowhere, so the last good one stands. The hand-kept successions live in the list's reader, sp500_universe.

  refresh(fetch, folder)     one pass: -> the pages whose revision moved
  read(folder, at)           {"written": the moment the constituents' revision was written, "members": a frame, "changes": [(label, kind, ticker, name, of, of_name)]}, the newest revisions written at or before `at`
  first_seen(folder)         {a change row: the moment it was first read}
  Public                     the fetcher: the Wikipedia API

Run the rigs: python library/index_list.py --selftest"""
import datetime as dt
import gzip
import io
import json
import re
import sys
import urllib.parse
import urllib.request

import env                                               # before any native library: OpenBLAS reads its thread count as it loads (env.py)
import pandas as pd

import exchange_time as XT
import fileio
from paths import INDEX_LIST

PAGES = {"members": "List of S&P 500 companies", "changes": "Historical components of the S&P 500"}
API = "https://en.wikipedia.org/w/api.php"
AGENT = "OrchardIndexList/1.0 (one person's research tool; asks only revision ids unless a page changed)"
MEMBER_COLUMNS = ["Symbol", "Security", "GICS Sector", "GICS Sub-Industry", "Headquarters Location", "Date added", "CIK", "Founded"]
CHANGE_COLUMNS = [("Effective Date", "Effective Date"), ("Added", "Ticker"), ("Added", "Security"), ("Removed", "Ticker"), ("Removed", "Security"), ("Reason", "Reason"), ("Refs", "Refs")]
_FILE = re.compile(r"^(members|changes)~(\d+)\.json$")


def norm(s):
    """A ticker as the records carry it: dash form, and what a page's cell has beside it gone (the history writes 'JCP |' in a few old rows)."""
    return str(s).split("|")[0].replace(".", "-").strip()


def ask(**params):
    """The request as a public API expects one: who asks, what it accepts (JSON) and that a compressed reply is welcome, which `reply` then reads."""
    url = API + "?" + urllib.parse.urlencode(dict(params, format="json", formatversion="2"))
    return urllib.request.Request(url, headers={"User-Agent": AGENT, "Accept": "application/json", "Accept-Encoding": "gzip"})


def reply(r):
    """A reply's JSON, its body decoded as it says it was sent: gzip or as is; any other encoding is refused loudly."""
    body, coding = r.read(), (r.headers.get("Content-Encoding") or "identity").strip().lower()
    if coding == "gzip":
        body = gzip.decompress(body)
    elif coding != "identity":
        raise ValueError("the reply is sent as %r, which this reader does not decode" % coding)
    return json.loads(body.decode("utf-8"))


class Public:
    """The fetcher: revisions(titles) -> {title: (the revision's id, the moment it was written)}, body(revision id) -> the page's HTML as served."""

    def _get(self, **params):
        with urllib.request.urlopen(ask(**params), timeout=60) as r:
            return reply(r)

    def revisions(self, titles):
        got = self._get(action="query", prop="revisions", rvprop="ids|timestamp", titles="|".join(titles))["query"]["pages"]
        out = {}
        for page in got:
            rev = page["revisions"][0]
            out[page["title"]] = (int(rev["revid"]), XT.inst(dt.datetime.fromisoformat(rev["timestamp"].replace("Z", "+00:00"))))
        return out

    def body(self, revid):
        return self._get(action="parse", oldid=revid, prop="text")["parse"]["text"]


def _tables(html):
    return pd.read_html(io.StringIO(html), keep_default_na=False)


def parse_members(html):
    """The constituents' table: a frame, its Symbol in dash form as `sym`. Refused unless the table is exactly these columns and every row names a ticker and a security."""
    hit = [t for t in _tables(html) if [str(c) for c in t.columns] == MEMBER_COLUMNS]
    if len(hit) != 1:
        raise ValueError("the constituents' page holds %d tables of the columns %s" % (len(hit), MEMBER_COLUMNS))
    frame = hit[0].copy()
    if not len(frame) or (frame["Symbol"].astype(str).str.strip() == "").any() or (frame["Security"].astype(str).str.strip() == "").any():
        raise ValueError("the constituents' table has a row with no ticker or no name")
    frame["sym"] = frame["Symbol"].map(norm)
    if frame["sym"].duplicated().any():
        raise ValueError("the constituents' table names a ticker twice: %s" % sorted(frame["sym"][frame["sym"].duplicated()]))
    return frame


def _label(text):
    """A row's date as the calendar's label: strict, the page's one format."""
    return dt.datetime.strptime(str(text).strip(), "%B %d, %Y").strftime("%Y-%m-%d")


def parse_changes(html):
    """The history's table: [(label, kind, ticker, name, None, None)], an added and a removed row for each side the row states. Refused unless the table is exactly these columns, every row's date reads and it states a side."""
    hit = [t for t in _tables(html) if [tuple(str(x) for x in c) if isinstance(c, tuple) else c for c in t.columns] == CHANGE_COLUMNS]
    if len(hit) != 1:
        raise ValueError("the history's page holds %d tables of the columns %s" % (len(hit), CHANGE_COLUMNS))
    out = []
    for row in hit[0].values.tolist():
        when, added, a_name, removed, r_name = str(row[0]), str(row[1]).strip(), str(row[2]).strip(), str(row[3]).strip(), str(row[4]).strip()
        if when == CHANGE_COLUMNS[0][1]:
            continue                                                 # a header the table repeats
        label = _label(when)
        if not added and not removed:
            raise ValueError("the history's table has a row of %s with neither side" % label)
        if added:
            out.append((label, "added", norm(added), a_name or None, None, None))
        if removed:
            out.append((label, "removed", norm(removed), r_name or None, None, None))
    return sorted(out, key=lambda c: c[0])


_PARSE = {"members": parse_members, "changes": parse_changes}


def _held(folder):
    """{kind: [(the moment written, the revision's id, its file)]} oldest first."""
    out = {k: [] for k in PAGES}
    if not folder.exists():
        return out
    for p in folder.glob("*.json"):
        m = _FILE.match(p.name)
        if m:
            out[m.group(1)].append((fileio.read_json(p)["written"], int(m.group(2)), p))
    return {k: sorted(v, key=lambda x: (x[0], x[1])) for k, v in out.items()}


def refresh(fetch=None, folder=None, now=None):
    """One pass: a page whose revision is one not yet held is fetched, parsed strictly and kept as sent. -> the kinds that moved. A reply that does not parse raises and keeps nothing; the last good one stands."""
    fetch = fetch or Public()
    folder = folder or INDEX_LIST
    said = fetch.revisions(list(PAGES.values()))
    moved = []
    for kind, title in PAGES.items():
        revid, written = said[title]
        path = folder / ("%s~%d.json" % (kind, revid))
        if path.exists():
            continue
        html = fetch.body(revid)
        _PARSE[kind](html)
        fileio.write_bytes(path, json.dumps({"page": title, "revision": revid, "written": int(written), "read": int(now if now is not None else XT.now_ns()), "body": html}).encode("utf-8"))
        moved.append(kind)
    return moved


_MEMO = {}


def _parsed(kind, path):
    key = (str(path), fileio.stat(path).st_mtime_ns)
    if key not in _MEMO:
        _MEMO[key] = _PARSE[kind](fileio.read_json(path)["body"])
    return _MEMO[key]


def read(folder=None, at=None):
    """The list as the pages said it: the newest revision of each written at or before the moment `at` (the clock's by default, a frozen world's frozen moment). Raises when a page has no such revision: the refresh writes them."""
    folder = folder or INDEX_LIST
    at = XT.now_ns() if at is None else at
    held = _held(folder)
    got = {}
    for kind in PAGES:
        fit = [h for h in held[kind] if h[0] <= at]
        if not fit:
            raise RuntimeError("the S&P list's %s page is not in the store (%s): the refresh process reads it (index_list.refresh)" % (kind, folder))
        got[kind] = fit[-1]
    return {"written": got["members"][0], "members": _parsed("members", got["members"][2]), "changes": _parsed("changes", got["changes"][2])}


def first_seen(folder=None):
    """{a change row: the moment we first read a page saying it}: each row kept with the moment it was seen, derived by walking the replies."""
    folder = folder or INDEX_LIST
    out = {}
    for _w, _r, path in sorted(_held(folder)["changes"], key=lambda h: fileio.read_json(h[2])["read"]):
        seen = fileio.read_json(path)["read"]
        for row in _parsed("changes", path):
            out.setdefault(row, seen)
    return out


def _page(columns, rows):
    head = "".join("<th>%s</th>" % c for c in columns)
    body = "".join("<tr>%s</tr>" % "".join("<td>%s</td>" % v for v in r) for r in rows)
    return "<table><thead><tr>%s</tr></thead><tbody>%s</tbody></table>" % (head, body)


def members_page(rows):
    """A hand constituents' page for a rig, in the page's own shape: rows of (ticker, name, sector, cik)."""
    return _page(MEMBER_COLUMNS, [(t, n, s, "x", "x", "2000-01-03", c, "1900") for t, n, s, c in rows])


def changes_page(rows):
    """A hand history's page for a rig, in the page's own shape: rows of (date as the page writes it, added ticker, added name, removed ticker, removed name)."""
    head = '<tr><th rowspan="2">Effective Date</th><th colspan="2">Added</th><th colspan="2">Removed</th><th rowspan="2">Reason</th><th rowspan="2">Refs</th></tr><tr><th>Ticker</th><th>Security</th><th>Ticker</th><th>Security</th></tr>'
    body = "".join("<tr>%s</tr>" % "".join("<td>%s</td>" % v for v in (list(r) + ["a reason", "[1]"])) for r in rows)
    return "<table><thead>%s</thead><tbody>%s</tbody></table>" % (head, body)


class Hand:
    """A rig's fetcher: revisions and bodies from a hand dict {title: (revision id, moment written, html)}; counts what it was asked."""

    def __init__(self, pages):
        self.pages, self.bodies, self.asks = pages, 0, 0

    def revisions(self, titles):
        self.asks += 1
        return {t: self.pages[t][:2] for t in titles}

    def body(self, revid):
        self.bodies += 1
        return next(p[2] for p in self.pages.values() if p[0] == revid)


def _selftest():
    import pathlib
    import scratch
    fails = []

    def chk(name, cond, got=""):
        print(("PASS  " if cond else "FAIL  ") + name + ("" if cond else "  got " + str(got)))
        if not cond:
            fails.append(name)
    folder = pathlib.Path(scratch.folder(prefix="orchard-index-list-"))
    M, C = PAGES["members"], PAGES["changes"]
    html_m = members_page([("ECHO", "EchoStar", "Communication Services", "1415404"), ("BRK.B", "Berkshire", "Financials", "1067983"), ("NA", "A ticker pandas would read as nothing", "Energy", "1")])
    html_c = changes_page([("October 6, 2026", "TWLO", "Twilio", "WBD", "Warner Bros. Discovery"), ("October 1, 2026", "VYLR", "Vylor", "", ""), ("June 30, 2026", "", "", "CAG", "Conagra Brands")])
    hand = Hand({M: (10, 1000, html_m), C: (20, 2000, html_c)})
    moved = refresh(hand, folder, now=5000)
    chk("A NEW REVISION IS READ AND KEPT AS SENT, under its revision, with the moment written and the moment read", sorted(moved) == ["changes", "members"] and fileio.read_json(folder / "members~10.json")["body"] == html_m and fileio.read_json(folder / "changes~20.json")["read"] == 5000 and hand.bodies == 2, moved)
    L = read(folder, at=9000)
    chk("the constituents' rows: dash form in `sym`, a ticker that reads as a missing value kept as itself, the frame's own columns", list(L["members"]["sym"]) == ["ECHO", "BRK-B", "NA"] and L["members"]["CIK"].tolist()[0] == 1415404 and L["written"] == 1000, L)
    chk("the history's rows: its date read as the calendar's label, oldest first, an added and a removed row for each side stated", L["changes"] == [("2026-06-30", "removed", "CAG", "Conagra Brands", None, None), ("2026-10-01", "added", "VYLR", "Vylor", None, None), ("2026-10-06", "added", "TWLO", "Twilio", None, None), ("2026-10-06", "removed", "WBD", "Warner Bros. Discovery", None, None)], L["changes"])
    before = sorted(p.stat().st_mtime_ns for p in folder.iterdir())
    bodies = hand.bodies
    chk("AN UNCHANGED REVISION: a pass asks the revision ids alone, fetches no body and writes nothing", refresh(hand, folder, now=6000) == [] and hand.bodies == bodies and sorted(p.stat().st_mtime_ns for p in folder.iterdir()) == before)
    html_c2 = changes_page([("November 1, 2026", "NEW", "New Co", "VYLR", "Vylor"), ("October 6, 2026", "TWLO", "Twilio", "WBD", "Warner Bros. Discovery"), ("October 1, 2026", "VYLR", "Vylor", "", ""), ("June 30, 2026", "", "", "CAG", "Conagra Brands")])
    hand.pages[C] = (21, 3000, html_c2)
    chk("a page that moved: only that page's body is fetched", refresh(hand, folder, now=7000) == ["changes"] and hand.bodies == bodies + 1)
    seen = first_seen(folder)
    chk("EACH ROW WITH THE MOMENT IT WAS SEEN: derived from the replies, an old row at its first reading, a new one at the reading that first said it", seen[("2026-06-30", "removed", "CAG", "Conagra Brands", None, None)] == 5000 and seen[("2026-11-01", "added", "NEW", "New Co", None, None)] == 7000, seen)
    chk("A FROZEN WORLD reads the newest revision written at or before its moment, so a later one cannot move it", len(read(folder, at=2500)["changes"]) == 4 and len(read(folder, at=3500)["changes"]) == 6, read(folder, at=2500)["changes"])
    try:
        read(folder, at=500)
        chk("no revision by that moment is refused loudly and names its writer", False)
    except RuntimeError as ex:
        chk("no revision by that moment is refused loudly and names its writer", "index_list.refresh" in str(ex), ex)
    bad = {"members, a column renamed": (members_page([("A", "B", "C", "1")]).replace("Symbol", "Ticker"), M), "members, a row with no ticker": (members_page([("", "B", "C", "1")]), M), "members, a ticker twice": (members_page([("A", "B", "C", "1"), ("A", "D", "C", "2")]), M),
           "changes, a date it cannot read": (changes_page([("Oct 6 2026", "A", "B", "", "")]), C), "changes, a row with neither side": (changes_page([("October 6, 2026", "", "", "", "")]), C), "changes, no table": ("<p>a page rewritten</p>", C)}
    for word, (html, title) in bad.items():
        keep = dict(hand.pages)
        hand.pages[title] = (99, 4000, html)
        names = sorted(p.name for p in folder.iterdir())
        try:
            refresh(hand, folder, now=8000)
            chk("A REPLY THAT DOES NOT PARSE IS REFUSED LOUDLY AND KEPT NOWHERE, the last good one standing: " + word, False)
        except ValueError:
            chk("A REPLY THAT DOES NOT PARSE IS REFUSED LOUDLY AND KEPT NOWHERE, the last good one standing: " + word, sorted(p.name for p in folder.iterdir()) == names and len(read(folder, at=9000)["changes"]) == 6)
        hand.pages = keep
    req = ask(action="query", titles="x")
    chk("THE ASK SAYS WHAT IT ACCEPTS: who asks, JSON, a compressed reply welcome", req.get_header("User-agent") == AGENT and req.get_header("Accept") == "application/json" and req.get_header("Accept-encoding") == "gzip", req.header_items())

    class Sent:
        """A made-up reply: a body and its headers, as urlopen hands one back."""

        def __init__(self, body, coding):
            self.body, self.headers = body, ({"Content-Encoding": coding} if coding else {})

        def read(self):
            return self.body
    said = {"query": {"pages": [{"title": "T", "revisions": [{"revid": 7}]}]}}
    raw = json.dumps(said).encode("utf-8")
    chk("A COMPRESSED REPLY IS READ: a gzip body decoded to the JSON sent", reply(Sent(gzip.compress(raw), "gzip")) == said)
    chk("a reply sent as is is read as is", reply(Sent(raw, None)) == said and reply(Sent(raw, "identity")) == said)
    try:
        reply(Sent(raw, "br"))
        chk("a reply in an encoding this reader does not decode is refused loudly", False)
    except ValueError as ex:
        chk("a reply in an encoding this reader does not decode is refused loudly", "'br'" in str(ex), ex)
    print("index_list selftest: " + ("PASS" if not fails else "FAIL %d" % len(fails)))
    return not fails


if __name__ == "__main__":
    if "--selftest" in sys.argv:
        sys.exit(0 if _selftest() else 1)
    print("moved", refresh())
