"""THE IDENTITY LEDGER - a ticker is not a security (keying prices by a ticker merges
the securities that passed it around, a bug; prices are keyed by identity).

THE FAULT. Every price record in the app is keyed by TICKER, and a ticker is a label that securities pass around: GPOR's old
shares were cancelled in November 2020 and a new company's shares took the letters in May 2021; AI was Arlington Asset until
C3.ai listed; AXON was Axovant until Axon Enterprise (until then AAXN) took it; WLL's shares were swapped for new ones overnight
in a bankruptcy. Read as one series these are +44,433 % trades, x528 "returns", and zigzags drawn through two companies.
Found 2026-09-22 through the monster trades of a universe study; measured: 216 discontinuities in the 2,401 world names, 83 of
them a different security.

THE SOURCE OF TRUTH. Polygon answers WHO A TICKER WAS ON A DATE (v3/reference/tickers/{T}?date=): the security's id (composite
figi), the company number (cik), the name. The id changes at every artifact and is unchanged across a real move (KODK x4 on
285M shares is one security). So identity is asked, never inferred from the price.

THE METHOD. For one ticker and its priced sessions: ask who it was on the first and the last; the same security -> one segment,
two calls. Different -> bisect to the session where it changed, about 2 x log2(n) calls per change (seek). What is asked only adds answers; THE RECORD IS A FUNCTION OF THE ANSWERS HELD
(segments), the same whatever order they came in, and no answer held is passed over. A change no answer shows is not known: a span whose two ends agree is not searched. Every answer is kept: a re-run asks nothing twice. A file holds only what was ANSWERED: that a ticker went on
trading quietly after its last answer is derived (_stood), written nowhere, and asked about again once it was trusted for SWEEP (due, ask_due).

SAME OR NOT (the id Polygon reports; where it has none, the company number):
  both sides carry an id            -> the ids decide
  else both carry a company number  -> the numbers decide (an id Polygon only assigned later is not a change)
  else                              -> nothing decides: one security while the ticker trades every session, another name alone recorded as UNDECIDED and never cut - a guess
                                       is not a fact; after a session missed another name (case, punctuation and the share-class boilerplate set aside) is another security.
AN EMPTY ANSWER IS NOT A FACT (2026-11-04, found on SATS: the ledger kept "unknown" for the first day of Strive's preferred, before Polygon had listed it, and one record ran across EchoStar and Strive):
it says what the source knew when it was asked, never who the ticker was. It is not kept; the next walk asks again.
A GAP ENDS A STRETCH WHERE THE REFERENCE STOPS LISTING THE TICKER (2026-11-04): the company number sticks to the ticker (Polygon answers Defiance's ETF on CAPA with the old SPAC's number), so it is
evidence only inside an unbroken stretch. Across a gap in the candles where the source does not list the ticker, only two matching ids prove one security (SMCI, off the exchange for 349 sessions); else
it is a new record. A split is visible and joined by hand in corrections.json; a stranger glued on is not visible. A gap the ticker stayed listed through (a halt, a thin name) ends nothing.

A CHANGE OF ID INSIDE ONE COMPANY with no absence is its own class (`same_company`): a reverse split Polygon's split feed lacks
(TRXC 1-for-13: a holder's wealth did not change: the price changes, the market value
does not) or a bankruptcy exchange (WLL, WOLF: old shares swapped for new at a ratio). The id cannot tell them apart and
the ratio is not in our data: cut by default, to be JOINED WITH AN ADJUSTMENT once the ratio is a confirmed fact.

THIS MODULE CHANGES NO PRICE DATA. It owns the ledger (.local/cache/ident2, the fact-store contract) and the report of every
cut it would make. Cutting the dataset's records by it is the next increment, after the list has been looked at.
Run the rigs: python library/identity.py --selftest      The report: python library/identity.py --report [world|full]
"""
import env                                               # before any native library: OpenBLAS reads its thread count as it loads (env.py)
import bisect
import hashlib
import json
import math
import re
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed

import factstore as fs
import fileio
import paths
import told
from paths import CACHE_ROOT

IDENT = CACHE_ROOT / "ident2"                      # who each ticker was, per asked date, and the segments that follow - one fact file per ticker
FIELDS = ("figi", "cik", "name", "type")
PARALLEL = 24                                      # identity calls in flight (small detail records; the paid plan has no cap)
_BOILER = re.compile(r"\b(common stock|common shares|ordinary shares|class [a-z]|american depositary shares?|inc|corp|corporation|company|co|ltd|limited|plc|holdings?|the)\b")


def answer(raw):
    """Polygon's detail record -> the identity facts we keep ({} = the source does not know this ticker on that date). Beside the
    three that decide identity, what the ENDED security's record will need and the current holder's reference facts cannot give
    (L3 Technologies must not wear JX Luxventure's name, sector and share count): the type, the industry code, the listing."""
    if not raw:
        return {}
    out = {"figi": raw.get("composite_figi") or None, "cik": raw.get("cik") or None, "name": raw.get("name") or None, "type": raw.get("type") or None}
    for k_src, k in (("sic_code", "sic"), ("sic_description", "sic_name"), ("primary_exchange", "exch"), ("list_date", "listed"), ("share_class_figi", "class_figi"),
                     ("share_class_shares_outstanding", "shares"), ("weighted_shares_outstanding", "wshares")):
        if raw.get(k_src) is not None:
            out[k] = raw[k_src]
    return out


def _norm(name):
    s = re.sub(r"[^a-z0-9 ]", " ", (name or "").lower())
    return " ".join(_BOILER.sub(" ", s).split())


def same(a, b):
    """BY WHAT BOTH ANSWERS NAME: True = one security, False = another, None = nothing both of them name decides it. The instrument ids where both carry
    one, else the company numbers where both carry one; never a name (segments says where a name counts)."""
    for k in ("figi", "cik"):
        if (a or {}).get(k) and (b or {}).get(k):
            return a[k] == b[k]
    return None


def unlisted_gaps(priced, known, ask, calendar):
    """THE GAP RULE over a ticker's priced sessions -> [(last, first)]: the gaps in the candles that the source did not list the ticker through. `known` is what the ledger holds; two
    answers on either side carrying one id prove the span and ask nothing. Else (another id too: the company number that sticks to a ticker would call it one company, BCOR's ETF on Blucora's) the gap's first and last missing sessions are asked: listed at both, it ended nothing. Not listed, the ends are asked: two
    matching ids are one security, both ends unknown to the source are one stretch of not-knowing, anything else is a new record."""
    ci = {d: i for i, d in enumerate(calendar)}
    answered = sorted(d for d, x in known.items() if x)
    out = []
    for a, b in zip(priced, priced[1:]):
        if ci[b] - ci[a] <= 1:
            continue
        i, j = bisect.bisect_right(answered, a) - 1, bisect.bisect_left(answered, b)
        x, y = known[answered[i]] if i >= 0 else {}, known[answered[j]] if j < len(answered) else {}
        if x.get("figi") and x.get("figi") == y.get("figi"):
            continue                                              # one id on either side proves the span, and asks nothing
        if ask(calendar[ci[a] + 1]) and ask(calendar[ci[b] - 1]):
            continue
        before, after = ask(a), ask(b)
        if (not before and not after) or (before.get("figi") and before.get("figi") == after.get("figi")):
            continue
        out.append((a, b))
    return out


def runs(asked, gaps=()):
    """WHAT THE ANSWERS SAY, NOTHING LOST FOR WHAT IS MADE OF THEM -> [[first day, last day, the answer of the first]], in the days' order: the answers that
    follow each other and name the same id, number and name are one run; a run ends at a gap the ticker was not listed through (`gaps`)."""
    firsts, out, was = sorted(b for _a, b in gaps), [], None
    for d in sorted(d for d, x in asked.items() if x):
        x = asked[d]
        k = (x.get("figi"), x.get("cik"), _norm(x.get("name")), bisect.bisect_right(firsts, d))
        if k == was:
            out[-1][1] = d
        else:
            out.append([d, d, x])
            was = k
    return out


def _newest(answers):
    """Who one security is by its answers in the days' order: each thing said of it by the newest that says it ({} of none)."""
    out = {}
    for x in answers:
        out = {**out, **{k: v for k, v in x.items() if v}}
    return out


def segments(traded, said, gaps, ci):
    """THE RECORD OF ONE TICKER, A FUNCTION OF THE ANSWERS HELD AND OF NOTHING ELSE - not of the order they were asked in, nor of what was made of fewer of
    them. `traded`: its priced sessions; `said`: its answers (runs); `gaps`: [(last, first)] it was not listed through (unlisted_gaps); `ci`: {session: its place in the
    calendar}. -> (segments [{"from", "to", "id": what it is by its newest answer (_newest), {} where there is none, "ids": [[first day, last day, figi, number]] of its answers}], boundaries
    [{"last", "first", "kind", "before", "after"}] between two adjacent priced sessions; "unlisted" where the gap is one of `gaps`, "absent" where sessions were missed across it and no
    answer held shows the source listing it through them).
    EVERY ANSWER IS READ, each against what is known of the security before it - the last id and the last number any answer since the boundary before it gave:
      another by what both name (same)       -> "different", or "same_company" (another id, one company number)
      nothing both name decides it           -> A NAME ALONE DECIDES ONLY ACROSS AN ABSENCE: another name after a session missed is "different" (a stranger glued
                                                on is not visible); while the ticker trades every session a label does not pass from one security to another, so
                                                another name is "undecided" - recorded, never a cut, a guess is not a fact (DDT: one day's answer without its number)
      a gap the ticker was not listed through -> "unlisted", unless one id stands on both sides of it
    A change is placed at the first session an answer shows it; seek asks the days that place it exactly."""
    n, stretches, cut = len(traded), [], {}
    for d0, d1, x in said:
        k0 = bisect.bisect_left(traded, d0)
        if k0 < n:
            if stretches and stretches[-1][0] == k0:              # answers of missed sessions alone: what the ticker was while it did not trade is no session's
                stretches.pop()
            stretches.append((k0, max(k0, bisect.bisect_right(traded, d1) - 1), x, d0, d1))
    at_gap = {}                                                   # {the session after a gap it was not listed through: it ends a stretch}
    for a, b in gaps:
        k = bisect.bisect_left(traded, b)                         # where the absence lies among the sessions as they stand now: the store may have taken in a session of it since, or hold one beside it no more
        while 0 < k < n and traded[k] > a and ci[traded[k]] - ci[traded[k - 1]] == 1:
            k -= 1
        if 0 < k < n and traded[k] > a:
            left = next((x["figi"] for k0, _k, x, _a, _b in reversed(stretches) if k0 < k and x.get("figi")), None)
            right = next((x["figi"] for k0, _k, x, _a, _b in stretches if k0 >= k and x.get("figi")), None)
            at_gap[k] = left is None or left != right
    known, last, end = {}, None, 0                                # what is known of the security; its last answer; that answer's last session
    for k0, k1, x, _a, _b in stretches:
        for k in [k for k, ends in at_gap.items() if ends and end < k <= k0 and k not in cut]:
            v = same(known, x) if k == k0 else None
            cut[k] = ("different" if v is False and not (known.get("cik") and known.get("cik") == x.get("cik")) else "unlisted", dict(last or {}, **known), x if k == k0 else {})
            known, last = {}, None
        if last is not None:
            v = same(known, x)
            missed = ci[traded[k0]] - ci[traded[end]] != k0 - end
            renamed = _norm(last.get("name")) and _norm(x.get("name")) and _norm(last["name"]) != _norm(x["name"])
            if v is False or (v is None and renamed):
                kind = "same_company" if v is False and known.get("cik") and known.get("cik") == x.get("cik") else ("different" if v is False or missed else "undecided")
                cut[k0] = (kind, dict(last, **known), x)
                if kind != "undecided":
                    known = {}
        known = {**known, **{k: x[k] for k in ("figi", "cik") if x.get(k)}}
        last, end = x, k1
    for k, ends in at_gap.items():
        if k not in cut:                                          # after the last answer; or one id on both sides of it: it ends nothing, and that it was not listed through stays said
            cut[k] = ("unlisted" if ends else "undecided", dict(last or {}, **known), {})
    held_on = lambda i: any(ci.get(d0, n + i) <= i <= ci.get(d1, -1) for d0, d1, _x in said)
    bounds = []
    for k, (kind, x, y) in sorted(cut.items()):
        a, b = ci[traded[k - 1]] + 1, ci[traded[k]] - 1                # the first and the last session missed across it
        bounds.append(dict({"last": traded[k - 1], "first": traded[k], "kind": kind, "before": x, "after": y},
                           **({"unlisted": True} if k in at_gap else {}), **({} if a > b or (k not in at_gap and held_on(a) and held_on(b)) else {"absent": True})))
    starts = [0] + [k for k in sorted(cut) if cut[k][0] != "undecided"] + [n]
    segs = []
    for a, b in zip(starts, starts[1:]):
        inside = [x for x in stretches if a <= x[0] < b]
        segs.append({"from": traded[a], "to": traded[b - 1], "id": _newest([x for _k, _j, x, _a, _b in inside]), "ids": [[d0, d1, x.get("figi"), x.get("cik")] for _k, _j, x, d0, d1 in inside]})
    return segs, bounds


def seek(traded, asked, ask, gaps, ci):
    """WHICH DAYS ARE ASKED, and nothing about what the answers mean: the first and the newest session, then, while a change is known but not where it lies, the
    sessions between its two sides, halved (about log2(n) for each) - until the session before every change was looked at. It only adds answers
    (`ask` keeps them in `asked`); what they say is segments'."""
    looked = set()

    def at(k):
        looked.add(k)
        return ask(traded[k])
    at(0)
    at(len(traded) - 1)
    while True:
        said = runs(asked, gaps)
        todo = None
        for b in segments(traded, said, gaps, ci)[1]:
            k = bisect.bisect_left(traded, b["first"])
            if b["kind"] in ("different", "same_company") and not b.get("unlisted") and k - 1 not in looked and not asked.get(traded[k - 1]):
                todo, y = k, b["after"]
                break
        if todo is None:
            return
        lo, hi = max((bisect.bisect_right(traded, d1) - 1 for _d, d1, _x in said if d1 < traded[todo]), default=0), todo
        while hi - lo > 1:
            mid = (lo + hi) // 2
            x = at(mid)
            v = same(x, y)
            if v is True or (v is None and x and _norm(x.get("name")) == _norm(y.get("name"))):
                hi = mid
            else:
                lo = mid
        looked.add(hi - 1)


_TOLD = {}                                         # str(a ledger's folder) -> what its files said (told.Told), this process's one table of it (_told)
_HELD = {}                                         # str(a ledger's folder) -> (the disk's words of its files, held()'s answer under them)


def _told(folder):
    """WHAT THE LEDGER'S FILES SAID, by this process and by those before it (told.py), each under the disk's word of it: a kept derivation of the files and
    of the code that reads them, so it stands at the kept root (paths.kept_dir) for the machine's ledger, beside a rig's own for a rig's."""
    import kept                                          # the one identity of code; imported here - it stands above this layer
    if str(folder) not in _TOLD:
        home = paths.kept_dir("facts") if folder == IDENT else folder.with_name(folder.name + "~said")
        _TOLD[str(folder)] = told.Told(home, "ledger", folder, kept.code_id(_said_by, _answered, _evidence, runs, _norm), lambda x: json.dumps(x, separators=(",", ":")).encode("utf-8"), lambda raw: json.loads(raw))
    return _TOLD[str(folder)]


def _answered(asked):
    """The newest date the source named the ticker on, None when it never did."""
    return max((d for d, x in (asked or {}).items() if x), default=None)


def _evidence(rec):
    """What a file of the ledger holds that the source said: its answers, and the gaps it was not listed through - an answer that named nobody is not kept,
    so what it told of a gap is read from the gap's boundary."""
    return rec.get("asked") or {}, [(b["last"], b["first"]) for b in rec.get("boundaries") or () if b.get("unlisted") or b["kind"] == "unlisted"]


def _said_by(folder, name):
    """What one file of the ledger says: the sessions it covers (first, last), its answers (`runs`) and the gaps it was not listed through (`gaps`) - all a record is
    made from (segments; what the file says was made of them when it was written is not read) - the newest date the
    source named the ticker on (`answered`), when it was written - and `says`, an id of what the records are made from (the last answer's last day is not
    in it: asked again and named the same, nothing moved). None for a file that says nothing yet."""
    rec = fs.read(folder, paths.fact_ticker(name)) or {}
    if not rec.get("segments"):
        return None
    asked, gaps = _evidence(rec)
    said = runs(asked, gaps)
    says_ = json.dumps([rec.get("first"), said[:-1], [x[::2] for x in said[-1:]], gaps], sort_keys=True)
    return {"first": rec.get("first"), "last": rec.get("last"), "runs": said, "gaps": gaps, "answered": _answered(asked), "fetched": rec.get("fetched"),
            "says": hashlib.sha256(says_.encode("utf-8")).hexdigest()[:16]}


def held(root=None):
    """THE LEDGER AS IT STANDS, THE ONE READ OF IT -> {ticker: _said_by}: a file is opened only when the disk's word of it moved since it was last read, by
    this process or one before it. A file holds only what the source ANSWERED; that a ticker went on trading after it is derived (_stood), never read
    off the file."""
    folder = root or IDENT
    words = fs.words(folder)
    was = _HELD.get(str(folder))
    if was is None or was[0] != words:
        t = _told(folder)
        read = {paths.fact_ticker(name): fileio.under_word(t, name, tuple(word[:2]), lambda name=name: _said_by(folder, name)) for name, word in words.items()}
        t.keep()
        was = _HELD[str(folder)] = (words, {k: v for k, v in read.items() if v is not None})
    return was[1]


def says(root=None):
    """WHICH VERSION OF THE LEDGER STANDS, ticker by ticker, in what the records are made from -> {ticker: id} (_said_by's `says`): moved by an answer that says
    something else, never by one that says the same of a later day."""
    return {t: rec["says"] for t, rec in held(root).items()}


def resolve(ticker, traded, fetch, calendar, root=None, now=None, stood=None):
    """One ticker through the ledger: the stored answers are reused, the sessions seek names are asked, the record written only if it moved. An empty answer is this walk's alone: it is not kept.
    `stood`: what the ledger says of it with its newest sessions taken on trust (_stood), for a ticker asked only who it is now: where the source names
    nobody on its newest session nothing was learned - it was asked (the check noted), and what stood stands. A gap is asked about once: those
    before the last session the file covers were."""
    folder = root or IDENT
    rec = fs.read(folder, ticker) or {}
    if rec.get("first") != traded[0]:                               # another history of it: what was answered stands, its gaps are asked about anew
        rec = {"asked": rec.get("asked")}
    asked, gaps = _evidence(rec)
    asked = dict(asked)
    unknown = {}

    def ask(d):
        if d in asked:
            return asked[d]
        if d not in unknown:
            got = answer(fetch.identity(ticker, d))
            if got:
                asked[d] = got
                return got
            unknown[d] = {}
        return unknown[d]

    if stood is not None and not ask(traded[-1]):
        fs.note_checked(folder, ticker, now)
        return stood
    ci = {d: i for i, d in enumerate(calendar)}
    seek(traded, asked, ask, gaps, ci)
    k = bisect.bisect_right(traded, rec["last"]) - 1 if rec.get("last") else 0
    gaps = gaps + unlisted_gaps(traded[max(k, 0):], asked, ask, calendar)
    seek(traded, asked, ask, gaps, ci)                              # what the gaps' answers showed is placed too
    segs, bounds = segments(traded, runs(asked, gaps), gaps, ci)
    fs.write(folder, ticker, {"asked": asked, "segments": segs, "boundaries": bounds, "first": traded[0], "last": traded[-1]}, now)
    return segs, bounds


BEHIND = "the ledger's holder has not seen its newest sessions"   # what a reader of the ledger that asks nothing says of a ticker the ledger does not reach (sync, read_only)
SWEEP = 30 * 86400                                 # s: a ticker whose newest sessions were taken on trust is asked again at least this often


def _quiet(days, closes, k, ci):
    """The sessions after days[k] continue it with nothing that could hide a change of security: no session missed, no close
    beyond x CONTINUOUS of the one before. (A label cannot pass to another security while it trades every day at a continuous
    price - the old one must stop first; and one company's new id at a continuous price is not a cut anyway.)"""
    for j in range(k + 1, len(days)):
        if ci.get(days[j], -9) - ci.get(days[j - 1], -99) != 1:
            return False
        a, b = closes[j - 1], closes[j]
        if not a or not b or not (1 / CONTINUOUS <= b / a <= CONTINUOUS):
            return False
    return True


def _stood(rec, traded, closes, ci):
    """WHO A TICKER IS THROUGH ITS NEWEST SESSION, DERIVED from what the ledger holds of it (`rec`, held) and the sessions it traded -> (segments, boundaries:
    segments), the last one carried on through the sessions after the last the file covers where they continue it quietly (_quiet). None where
    only the source can say: nothing held, a record that begins elsewhere, or an absence or a jump after it."""
    if rec is None or rec["first"] != traded[0] or rec["last"] not in traded:
        return None
    if rec["last"] != traded[-1] and not _quiet(traded, closes, traded.index(rec["last"]), ci):
        return None
    return segments(traded, rec["runs"], rec["gaps"], ci)


def _ask(work, tickers, fetch, calendar, folder, progress=None, now=None, until=None):
    """The source asked of the tickers in `work` ({ticker: what stands of it, or None: resolve's `stood`}), in its order, PARALLEL at a time -> ({ticker:
    (segments, boundaries)}, errors). A failure leaves that ticker for the next pass (the fact-store contract). `until`: asks that can wait are
    begun only before that moment, and not after the source failed ingest.ABORT_AFTER times running."""
    import ingest
    out, errors, failing = {}, [], [0]

    def one(t):
        if until is not None and (time.time() >= until or failing[0] >= ingest.ABORT_AFTER):
            return None
        try:
            got = resolve(t, tickers[t][0], fetch, calendar, folder, now, work[t])
        except Exception:
            failing[0] += 1
            raise
        failing[0] = 0
        return got
    with ThreadPoolExecutor(max_workers=PARALLEL) as ex:
        futs = {ex.submit(one, t): t for t in work}
        for done, f in enumerate(as_completed(futs), 1):
            try:
                got = f.result()
                if got is not None:
                    out[futs[f]] = got
            except Exception as e:                                # transient or not, nothing was written: the next pass asks again
                errors.append((futs[f], repr(e)[:120]))
            if progress and (done % 50 == 0 or done == len(work)):
                progress(done, len(work))
    fs.flush_checked(folder)
    return out, errors


def sync(tickers, fetch, calendar, root=None, progress=None, now=None, read_only=False):
    """{ticker: (priced dates, their closes)} -> ({ticker: (days, segments, boundaries)}, errors). THE UPKEEP RULE: a ticker
    whose new sessions continue QUIETLY from the ledger's last is taken without a question and nothing is written of it (12,000 living tickers are
    not asked every day; that it went on is derived, _stood); an absence, a jump, a first sight, or a ticker trading now whose newest stretch the
    source has not named yet - asked. One that is only due (taken on trust for SWEEP) is not asked here and holds nothing: ask_due's. A transient
    failure leaves that ticker for the next pass (the fact-store contract). READ ONLY (a process that does
    not hold the ledger's location: a candidate's own pass making the world its code reads): nothing is asked and nothing written - what stands is derived
    the same way, and a ticker only the source can say is an error, BEHIND: the ledger's holder has not seen its newest sessions, and its sessions
    after the record would belong to no security (records() maps a piece to the candles between its from and to)."""
    folder = root or IDENT
    ci = {d: i for i, d in enumerate(calendar)}
    out, work, errors, ledger = {}, {}, [], held(folder)
    for t, (days, closes) in tickers.items():
        if not len(days):
            continue
        rec = ledger.get(t)
        at = _stood(rec, days, closes, ci)
        if at is not None and (read_only or days[-1] != calendar[-1] or (rec["answered"] or "") >= at[0][-1]["from"]):
            out[t] = (days,) + tuple(at)
        elif read_only:
            errors.append((t, BEHIND))
        else:
            work[t] = at
    if work:
        got, failed = _ask(work, tickers, fetch, calendar, folder, progress, now)
        out.update({t: (tickers[t][0],) + tuple(x) for t, x in got.items()})
        errors += failed
    return out, errors


def due(tickers, calendar, root=None, now=None):
    """THE TICKERS ONLY DUE, the one longest taken on trust first -> [ticker]: what the ledger says of it stands, and its newest session is more than SWEEP
    after the newest date the source named it on. How long it was trusted is read from the answers themselves; one the source was asked of since
    and named nobody (the check noted after the file was written: resolve) is asked again once that is SWEEP old."""
    folder = root or IDENT
    ci, ledger, out = {d: i for i, d in enumerate(calendar)}, held(folder), []
    for t, (traded, closes) in tickers.items():
        rec = ledger.get(t)
        if rec is None or not len(traded) or rec["answered"] is None or _days_between(rec["answered"], traded[-1]) * 86400 <= SWEEP or _stood(rec, traded, closes, ci) is None:
            continue
        if (fs.checked_at(folder, t) or "") > (rec["fetched"] or "") and not fs.checked_older_than(folder, t, SWEEP, now):
            continue
        out.append((rec["answered"], t))
    return [t for _d, t in sorted(out)]


def ask_due(tickers, fetch, calendar, until, root=None, progress=None, now=None):
    """THE TICKERS ONLY DUE, ASKED WHO THEY ARE NOW, the longest trusted first, none begun after the moment `until` -> {due, asked, left, errors}. Until its answer
    comes a ticker stays what it is, taken on trust: nothing waits for it."""
    folder = root or IDENT
    ci, ledger, names = {d: i for i, d in enumerate(calendar)}, held(folder), due(tickers, calendar, folder, now)
    got, errors = _ask({t: _stood(ledger[t], *tickers[t], ci) for t in names}, tickers, fetch, calendar, folder, progress, now, until)
    return {"due": len(names), "asked": len(got) + len(errors), "left": len(names) - len(got), "errors": errors}


# ---------------------------------------------------------------- from the ledger to RECORDS ---
ID_EPOCH = "2018-01-02"                            # THE PERMANENT ID'S ANCHOR (2026-10-08): fixed forever - the first session of the data when the ids were defined; a history fetched further back never moves it
ID_FORM = re.compile(r"[A-Z0-9][A-Za-z0-9\-]*@\d{4}-\d{2}-\d{2}")   # A PERMANENT ID'S FORM (permanent_id: the dataset's ticker @ a session), a whole value
LINE_SUBJECT = re.compile(r"~s(" + ID_FORM.pattern + r")(?![0-9])")   # A LINE'S SUBJECT IN THE LANGUAGE: the id after ~s


_WHEN = re.compile(r"\bwhen[\s\-]+(issued|distributed|i)\b", re.I)


def when_issued(ticker, facts):
    """A WHEN-ISSUED LINE (a separate market - contracts for shares not yet issued, at their own prices - so its
    own security, never joined with the shares it promises, before them or beside them): Polygon marks it two ways, both its own
    facts - the name says so (the Nasdaq lines: "... Common Stock When Issued" FVEVV, "... When-Issued" CEGVV, "... When Distributed"
    XBITV, a name cut at "... When I" FTAIV - never Ameriprise's "... Inc Wi", its own shares) or the symbol ends in Polygon's
    when-issued suffix, a lowercase w (the NYSE lines GEVw, ATUSw, SOLVw; a right when issued, AVKrw)."""
    return ticker.endswith("w") or bool(_WHEN.search((facts or {}).get("name") or ""))


def permanent_id(pieces):
    """A SECURITY'S PERMANENT ID (so data of different securities is never mixed):
    the ticker it carried on its first session on or after ID_EPOCH, @ that session - CPN@2018-01-02 is Calpine, CpN@2018-01-02
    Citigroup's preferred N, a company taking CPN in 2027 is CPN@2027-... Unique by construction (a ticker is one security's on any
    day), derived from the record's own history (every machine derives the same; nothing is stamped), moved by nothing later: a rename
    keeps the first ticker, an older history fetched one day keeps the anchor. A record that ended before the anchor (only an older
    history can hold one) is its first ticker @ its first session."""
    for pc in pieces:
        if pc["to"] >= ID_EPOCH:
            return "%s@%s" % (pc["ticker"], max(pc["from"], ID_EPOCH))
    return "%s@%s" % (pieces[0]["ticker"], pieces[0]["from"])


def unique_ids(recs):
    """Every id names one security - a record's permanent id and every id it absorbed (a boundary it holds that would have named
    another): two securities under one id would mix their data, so a duplicate stops the build naming it (it can only come from a
    ledger that broke its own rule: one ticker, one security, on any day)."""
    seen = {}
    for r in recs:
        for i in [r["id"]] + list(r.get("absorbed") or ()):
            if i in seen and seen[i] is not r:
                raise ValueError("two securities share the permanent id %s: %s and %s" % (i, [pc["ticker"] for pc in seen[i]["pieces"]], [pc["ticker"] for pc in r["pieces"]]))
            seen[i] = r


CONTINUOUS = 1.5                                   # a new id inside ONE company with the price within x1.5 across it is a legal reorganisation (BlackRock's holding company, Blackstone's conversion): the holder's position carried on, nothing is cut. Beyond it the prices on the two sides are not one series: cut, until the ratio is a confirmed fact


def corrections(path=None):
    """THE CONFIRMED FACTS that override what the source says or lacks (library/data/corrections.json, in git): per boundary
    {"ticker", "first": the first session AFTER it, "action": "join" | "cut" | "continues", "factor": the number every price BEFORE the boundary
    is multiplied by (a 1-for-13 reverse split = 13; volumes are divided by it), "of": for "continues", the ticker whose record this piece carries on where no id joins them, "source": where the fact was confirmed}.
    Nothing is ever inferred into this file (a guessed split is never applied)."""
    from pathlib import Path
    import paths
    f = Path(path) if path else paths.CORRECTIONS
    rows = json.loads(f.read_text(encoding="utf-8")) if f.exists() else []
    out = {}
    for r in rows:
        if r.get("action") not in ("join", "cut", "continues") or not r.get("ticker") or not r.get("first") or not r.get("source") or (r["action"] == "join" and not (r.get("factor") and r["factor"] > 0)) or (r["action"] == "continues" and not r.get("of")):
            raise ValueError(f"bad correction {r!r}")
        out[(r["ticker"], r["first"])] = r
    return out


def traded_through(candles, price):
    """THE FIRST SESSION AFTER A BOUNDARY TRADED THROUGH THE LAST PRICE BEFORE IT: some trade of the session was at or below `price`
    and some at or above it - the session's lowest low and highest high over whatever candles it is cut into, (high, low) each, so the
    answer is the same at every candle size (a session's extremes are its own, however it is cut). No candle: it traded nothing."""
    hs = [h for h, _l in candles]
    ls = [l for _h, l in candles]
    if not hs:
        return False
    return min(ls) <= price <= max(hs)


def _carried(seg, kind, traded):
    """THE ID OF ONE KIND ("figi": the instrument's, "cik": the company's number) A SEGMENT CARRIES AS OF EACH OF ITS SESSIONS -> [(its id, from, to)]: on any session the one
    its nearest answer gave, of two as near the earlier's. An answer that does not name that kind says nothing of it. `traded`: the ticker's sessions."""
    at = 2 if kind == "figi" else 3
    named = [x for x in seg["ids"] if x[at]]
    out, start = [], seg["from"]
    for x, then in zip(named, named[1:] + [None]):
        k = None if then is None else (bisect.bisect_right(traded, x[1]) - 1 + bisect.bisect_left(traded, then[0])) // 2
        to = seg["to"] if k is None else traded[k]
        if out and out[-1][0] == x[at]:
            out[-1] = (x[at], out[-1][1], to)
        else:
            out.append((x[at], start, to))
        start = None if k is None else traded[k + 1]
    return out


def _known_by(seg, newest):
    """THE IDENTITY A LINE IS KNOWN BY at one end of its segment (`newest`: its last day, else its first): ("figi", its instrument id) where any answer inside it
    names one, the nearest; else ("cik", its company number), the nearest; else None. An instrument id names the line; a company number names the
    REGISTRANT, every line it has (a fund trust's funds, an issuer's common beside its preferred) - the vendor's number as of the line's own day (ingest.Polygon.identity asks the
    reference as of that date; seen on STE and BG, where each side carries its own registrant's number - not proven for every line)."""
    for kind, at in (("figi", 2), ("cik", 3)):
        named = [x[at] for x in seg["ids"] if x[at]]
        if named:
            return kind, named[-1 if newest else 0]
    return None


def _alone(tickers, fixes):
    """-> alone(ticker, boundary): is each line of the boundary SHOWN to be under no other ticker on the far side, by the identity it
    is known by (_known_by)? `tickers`: every ticker's segments (records); a when-issued line never counts. By an instrument id, a line found under another ticker at any time
    on the far side - the old one from the first session after, the new one until the last before - is that line living elsewhere. By a company number alone, a line
    under another ticker that carries the number ON THE FAR SIDE'S OWN DAY - by that ticker's nearest answer (_carried), never an older one (BAM, which carried BN's number until
    2022; WKEY, WQEY itself until its rename) - cannot be told from it: not witnessed either way. A side known by no id of any kind
    is not witnessed, nor a boundary where a confirmed fact says the old line continues under another ticker. Judged on the lines as the ledger holds them, before any join is made."""
    continued = {(fx["of"], fx["first"]) for fx in fixes.values() if fx["action"] == "continues"}
    lines, old_of, new_of = {}, {}, {}                            # {an identity: [(ticker, from, to)]}; what a segment ending / beginning on a day is known by
    for t, (traded, segs, _b) in tickers.items():
        for sg in segs:
            if not when_issued(t, sg["id"]):
                for kind in ("figi", "cik"):
                    for i, fr, to in _carried(sg, kind, traded):
                        lines.setdefault((kind, i), []).append((t, fr, to))
        for a, b in zip(segs, segs[1:]):
            old_of[(t, a["to"])], new_of[(t, b["from"])] = _known_by(a, True), _known_by(b, False)

    def alone(ticker, b):
        old, new = old_of.get((ticker, b["last"])), new_of.get((ticker, b["first"]))
        if old is None or new is None or (ticker, b["first"]) in continued:
            return False
        if any(t != ticker and to >= b["first"] and (old[0] == "figi" or fr <= b["first"]) for t, fr, to in lines.get(old, ())):
            return False
        return not any(t != ticker and fr <= b["last"] and (new[0] == "figi" or to >= b["last"]) for t, fr, to in lines.get(new, ()))
    return alone


def came_back(segs, bounds):
    """A LABEL THAT COMES BACK NEVER LEFT -> {the first session after each boundary that is no change of security}: a ticker's identity changes and then
    changes back, and the source kept listing it all the while (no boundary between is an absence it is not shown listed through): it was one security throughout,
    and what lies between is the source's noise about one line (CMSpB, answered with its own registrant's number and its parent's by turns). The same id
    (same, by what each side is known by) on both sides witnesses the position more strongly than any price."""
    edge = lambda seg, newest: _newest([{"figi": x[2], "cik": x[3]} for x in (seg["ids"] if newest else seg["ids"][::-1])])
    absent = {b["first"] for b in bounds if b.get("absent")}
    edges = [(edge(sg, False), edge(sg, True)) for sg in segs]
    out = set()
    for i in range(len(segs)):
        for j in range(i + 1, len(segs)):
            if segs[j]["from"] in absent:
                break
            if same(edges[i][1], edges[j][0]) is True:
                out.update(x["from"] for x in segs[i + 1:j + 1])
    return out


def _standing(given):
    """THE INSTRUMENT IDS ONE PIECE IS JOINED BY, of those its answers gave in the days' order: an id between two answers of another id is contradicted by the answers around it - the source's noise about
    one line, as a label that comes back (came_back) - and joins nothing (VOLT, TACO and BID, each answered with another id for a day). An id the piece begins or ends with, or passes through for good, stands: the source changes
    a line's id at a split, and may name its first session by an id it never gives again (COHR, LSTA), so neither being alone nor being at an edge tells noise."""
    out, i = [], 0
    while i < len(given):
        out.append(given[i])
        i = len(given) - given[::-1].index(given[i])
    return out


def carried_on(ticker, b, across, fx, alone):
    """A CUT IS A POSITION THAT DID NOT CARRY ON: is the holder's position the same on both sides of one boundary of a ticker's
    sessions? A confirmed fact outranks everything (a join is joined, a cut or a continues is cut). Else by what the ledger knows:
    a boundary no id decides (undecided) joins - a guess is not a fact; an absence the reference did not list through (unlisted) is
    cut; one company's new instrument (same_company) joins when the price across it, after the feed's or a confirmed ratio, stays within
    x CONTINUOUS - the company number witnesses it, the price need only not contradict it; ANOTHER INSTRUMENT (different) joins only
    when the position is witnessed to carry on: no session missed across it, each line shown to be under no other ticker on the far side (_alone), and the first
    session after it traded through the last close before it, taken through the feed's or a confirmed ratio - an exchange at a ratio, a
    spin-off or another company's shares do not trade through the old close; what the candles do not show stays cut.
    across(ticker, last, first) -> {"missed": sessions of the calendar between, "ratio": the price across after the ratios, "through": traded_through}."""
    if fx is not None:
        return fx["action"] == "join"
    if b["kind"] == "undecided":
        return True
    if b["kind"] == "unlisted":
        return False
    ev = across(ticker, b["last"], b["first"])
    if b["kind"] == "same_company":
        x = ev["ratio"]
        return x is not None and 1 / CONTINUOUS <= x <= CONTINUOUS
    return ev["missed"] == 0 and ev["through"] is True and alone(ticker, b)


def _no_evidence(ticker, a, b):
    return {"missed": None, "ratio": None, "through": None}


def pieces(ticker, traded, segs, bounds, across, fixes, alone):
    """One ticker's priced sessions -> its PIECES [{"ticker", "from", "to", "absorbed"}]: cut at every boundary whose position did not
    carry on (carried_on) and the label did not come back from (came_back), whole across the rest; "absorbed": the ids T@D the ticker's boundaries of another instrument or another name inside the piece
    would have named had they been cut - the security that carried T on D, which the piece is."""
    out = []; start = traded[0]; absorbed = []
    back = came_back(segs, bounds)
    for d, b in sorted({b["first"]: b for b in bounds}.items()):
        if d not in traded:
            continue
        fx = fixes.get((ticker, d))
        if (fx is None and d in back) or carried_on(ticker, b, across, fx, alone):
            if fx is None and b["kind"] in ("different", "undecided"):
                absorbed.append("%s@%s" % (ticker, max(d, ID_EPOCH)))
            continue
        out.append({"ticker": ticker, "from": start, "to": traded[traded.index(d) - 1], "absorbed": absorbed}); start = d; absorbed = []
    out.append({"ticker": ticker, "from": start, "to": traded[-1], "absorbed": absorbed})
    return out


def _around_renames(allp, tickers):
    """A RENAME AND BACK (2026-11-04, FISV -> FI -> FISV): a piece holds a gap in which its own id priced under another ticker, wholly inside the gap, so the ticker was not this security's then: the piece
    is two, and the join by id makes one record of FISV, FI, FISV. Listings of one id that priced at the same time stay apart, and a when-issued line, its own security under another's id (GSKw inside GSK's gap at its
    consolidation), neither cuts a piece nor is cut."""
    holding = {}
    for pc in allp:
        if not when_issued(pc["ticker"], pc["facts"]):
            for f in pc["figis"]:
                holding.setdefault(f, []).append(pc)
    out = []
    for pc in allp:
        priced = tickers[pc["ticker"]][0]
        cuts = set()
        for f in (pc["figis"] if not when_issued(pc["ticker"], pc["facts"]) else ()):
            for other in holding[f]:
                if other["ticker"] == pc["ticker"]:
                    continue
                i = bisect.bisect_left(priced, other["from"])
                if 0 < i < len(priced) and priced[i - 1] >= pc["from"] and priced[i] <= pc["to"] and priced[i] > other["to"]:
                    cuts.add(i)
        start = pc["from"]
        for i in sorted(cuts):
            out.append(dict(pc, **{"from": start, "to": priced[i - 1], "absorbed": [x for x in pc["absorbed"] if start <= x.partition("@")[2] <= priced[i - 1]]}))
            start = priced[i]
        out.append(dict(pc, **{"from": start, "absorbed": [x for x in pc["absorbed"] if x.partition("@")[2] >= start]}))
    return out


def records(tickers, across=None, fixes=None):
    """{ticker: (days, segments, boundaries)} -> the RECORDS [{"id": its permanent id - the record's one name, "holder": it carries its
    last ticker today, "pieces": [...], "facts": the ledger's answer}], one per security: pieces cut by `pieces`, then JOINED ACROSS TICKERS where they are the same
    security id and do not overlap in time (AAXN's history is Axon's; FB's is Meta's) - A RENAME CONTINUES THE LINE THAT TRADED UNTIL
    IT (2026-10-08, after AlerisLife was found glued onto Five Star's three-day when-issued line instead of Five Star): of the records
    holding the id and ended under another label before the piece, the latest-ending; two ending together is undecided - no join; a
    when-issued line (when_issued) is never joined, either way. THE HOLDER (2026-10-08): the record that carried its last ticker last,
    by any piece any record holds - what that ticker names today (Polygon's reference facts, the S&P list, IBKR's symbol); a record
    whose last ticker another security took later is not (Bed Bath & Beyond's BBBY, Beyond's until it became NXH). THE NAME: the
    permanent id (permanent_id, unique_ids) - nothing else names a record."""
    fixes = fixes if fixes is not None else {}
    across = across or _no_evidence
    alone = _alone(tickers, fixes)
    allp = []
    for t, (days, segs, bounds) in tickers.items():
        if not len(days):
            continue
        ps = pieces(t, days, segs, bounds, across, fixes, alone)
        for pc in ps:                                             # a piece's ids: every instrument id its answers gave that stands (_standing); its facts: its newest segment's
            ids = [sg["id"] for sg in segs if sg["from"] <= pc["to"] and sg["to"] >= pc["from"] and sg.get("id")]
            pc["figis"] = _standing([x[2] for sg in segs for x in sg["ids"] if x[2] and sg["from"] <= pc["to"] and sg["to"] >= pc["from"]])
            pc["facts"] = ids[-1] if ids else {}
        allp += ps
    allp = _around_renames(allp, tickers)
    allp.sort(key=lambda pc: (pc["from"], pc["ticker"]))
    recs = []; open_by_figi = {}
    for pc in allp:
        wi = when_issued(pc["ticker"], pc["facts"])
        host = None
        said = fixes.get((pc["ticker"], pc["from"]))
        if said is not None and said["action"] == "continues":
            carriers = [r for r in recs if r["pieces"][-1]["ticker"] == said["of"] and r["pieces"][-1]["to"] < pc["from"]]
            if len(carriers) != 1:
                raise ValueError("%s %s continues %s: %d records carry it" % (pc["ticker"], pc["from"], said["of"], len(carriers)))
            host = carriers[0]
        elif not wi:
            ended = {id(r): r for f in pc["figis"] for r in open_by_figi.get(f, []) if r["pieces"][-1]["to"] < pc["from"] and r["pieces"][-1]["ticker"] != pc["ticker"]}
            ends = sorted(ended.values(), key=lambda r: r["pieces"][-1]["to"])
            if ends and (len(ends) == 1 or ends[-1]["pieces"][-1]["to"] != ends[-2]["pieces"][-1]["to"]):
                host = ends[-1]
        if host is None:
            host = {"pieces": []}; recs.append(host)
        host["pieces"].append(pc); host["facts"] = pc["facts"]
        if not wi:
            for f in pc["figis"]:
                held = open_by_figi.setdefault(f, [])
                if not any(x is host for x in held):
                    held.append(host)
    last_of = {}
    for r in recs:                                                # THE RECORD THAT CARRIED A TICKER LAST holds it - by every piece it holds, not its final one alone (2026-10-08: once Five Star's FVE joined AlerisLife, its 2018-2019 stretch was the latest record ENDING in FVE and took the plain name - and today's reference facts - though Five Star carried FVE until 2022)
        for pc in r["pieces"]:
            t = pc["ticker"]
            if t not in last_of or pc["to"] > last_of[t][0]:
                last_of[t] = (pc["to"], r)
    for r in recs:
        r["holder"] = last_of[r["pieces"][-1]["ticker"]][1] is r
        r["id"] = permanent_id(r["pieces"])
        r["absorbed"] = [x for pc in r["pieces"] for x in pc["absorbed"] if x != r["id"]]
    unique_ids(recs)
    return recs


# ---------------------------------------------------------------- splits, by identity (the store is RAW) ---
import math
GUARD_MIN = math.log(1.5)                          # a split smaller than x1.5 either way is applied unchecked (a scrip dividend of 1 % is not visible in a day's move)


def split_plausible(factor, move):
    """Do the raw closes across a split's day agree with it? `move` = the first close on or after the day over the last close
    before it, as traded (moves_across). A 4-for-1 (factor 0.25) should show a move near 0.25; a 1-for-13 (factor 13) a move
    near 13. Half-way in log terms is enough (the stock may also have moved that day). A move is always given: without prices
    across the day there is no split to judge (assign_splits)."""
    want = math.log(factor)                                       # the same way as the factor: a 4-for-1 (0.25) quarters the price, a 1-for-13 (13) multiplies it
    if abs(want) < GUARD_MIN:
        return True
    got = math.log(move)
    return (got * want > 0) and abs(got) >= abs(want) / 2


def _nearest(factors, move):
    """Of a day's factors, the one the move across the day shows: the nearest to it in log terms (the first of a tie, the
    factors in order)."""
    return min(sorted(factors), key=lambda f: abs(math.log(move) - math.log(f)))


def moves_across(sessions, closes_by):
    """THE PRICES ACROSS A SPLIT'S DAY, from the store's closes as traded: sessions = the store's sessions in order (ISO
    dates), closes_by = {ticker: (session indexes ascending, closes)}. -> move(pieces, day): over a record's pieces (each carries a
    ticker from one session to another), its first close on or after the day's session (a day with no session: the next session)
    over its last close before it, whatever lies between - None when the record has no close on one side: before the day's
    prices exist (a split announced for a day still to come), after the record ended, before it began."""
    import numpy as np
    at = {d: j for j, d in enumerate(sessions)}
    none = (np.empty(0, dtype=np.int64), np.empty(0))

    def move(pieces, day):
        k = bisect.bisect_left(sessions, day)
        before = after = None
        for pc in pieces:
            jx, cl = closes_by.get(pc["ticker"], none)
            a, b = (int(x) for x in (np.searchsorted(jx, at[pc["from"]]), np.searchsorted(jx, at[pc["to"]], side="right")))
            p = a + int(np.searchsorted(jx[a:b], k))
            i = next((i for i in range(p - 1, a - 1, -1) if cl[i] > 0), None)      # only the closes either side are read, a close of nothing passed over
            j = next((j for j in range(p, b) if cl[j] > 0), None)
            if i is not None and (before is None or jx[i] > before[0]):
                before = (int(jx[i]), float(cl[i]))
            if j is not None and (after is None or jx[j] < after[0]):
                after = (int(jx[j]), float(cl[j]))
        return after[1] / before[1] if (before is not None and after is not None) else None
    return move


def _days_between(a, b):
    import datetime as _dt
    return (_dt.date.fromisoformat(b) - _dt.date.fromisoformat(a)).days


def assign_splits(recs, feed, fixes, move):
    """EVERY SPLIT, TO THE SECURITY IT BELONGS TO (the store is raw): the feed is keyed by ticker, and a ticker is not a
    security, so each split record (label L, day d, factor f) is assigned: to the record that carried L on d; if none carried it
    that day, to the carrier CLOSEST IN TIME (a renamed company's later splits are filed under its new label; Banzai's split
    of 2026-05 is filed under PARA, the label it took that August). Polygon lists a renamed company's old splits under both its
    labels: both copies resolve to one record. A confirmed correction (library/data/corrections.json, action join) is one more
    such fact, and outranks the feed's records of its day.
    A SPLIT IS BORN WHEN IT EXECUTES (found on SNDK: the feed listed a 1-for-8 and a 1-for-9 for 2026-11-20, both
    were taken, and every bar before that day, then every bar, read divided by 72): the feed announces splits before their day
    and lists some twice, so a record of it is a claim, and the prices across its day are the fact. ONE SECURITY, ONE DAY, ONE
    SPLIT: `move(pieces, day)` (moves_across) gives the move of the record's closes across the day; of the day's factors the one
    the move shows (_nearest) is the split when the move agrees with it (split_plausible), and none of them is when it does not.
    BEFORE THERE ARE PRICES THERE IS NO SPLIT: a day the record has no close after (one still to come, or after the record ended)
    or none before (before it began) holds no split - a split announced for tomorrow changes nothing today and enters once its
    day's close is in the store, which rebuilds the facts (world.stale). Sets record["splits"] = [(day, f)], THE SECURITY'S
    SPLITS, one a day: every bar dated before `day` has its prices multiplied by f and its volume divided - a 1-for-20 reverse
    split = 20, a 4-for-1 = 0.25. The dataset stores the bars as traded and applies them on every read (dataset_query.series), as
    the candle layer does to minutes. Reports in assign_splits.rejected the feed's records the move did not choose or contradicts
    [(label, day, factor, move)], in assign_splits.unpriced the days with no prices across them [(label, day, factors)]."""
    carriers = {}                                                 # label -> [(from, to, record index)]
    for ri, r in enumerate(recs):
        for pc in r["pieces"]:
            carriers.setdefault(pc["ticker"], []).append((pc["from"], pc["to"], ri))
    for lst in carriers.values():
        lst.sort()
    facts = []
    for lab, lst in feed.items():
        for day, f in lst:
            facts.append((lab, day, float(f), False))
    for (lab, first), fx in fixes.items():
        if fx["action"] == "join" and fx.get("factor"):
            facts.append((lab, first, float(fx["factor"]), True))
    claims = {}                                                   # (record index, day) -> {"label": the first label filing it, "feed": {factors}, "confirmed": factor or None}
    for lab, day, f, sure in facts:
        spans = carriers.get(lab)
        if not spans:
            continue                                              # a label the dataset never saw: nobody's
        on = [ri for a_, b_, ri in spans if a_ <= day <= b_]
        if on:
            ri = on[0]
        else:                                                     # nobody carried the label that day: the carrier CLOSEST IN TIME - the one that had just given it up (a reverse split on the day of a rename is filed under the old label: BTX's 1-for-20 on the day it became ERNA) or the one about to take it (Banzai's split filed under PARA three months before it took the label, nine after Paramount left it)
            after = [(a_, ri) for a_, b_, ri in spans if a_ > day]
            before = [(b_, ri) for a_, b_, ri in spans if b_ < day]
            cand = []
            if after:
                cand.append((_days_between(day, min(after)[0]), min(after)[1]))
            if before:
                cand.append((_days_between(max(before)[0], day), max(before)[1]))
            ri = min(cand)[1]
        c = claims.setdefault((ri, day), {"label": lab, "feed": set(), "confirmed": None})
        if sure:
            c["confirmed"] = f
        else:
            c["feed"].add(f)
    owned = {}                                                    # record index -> [(day, factor)]
    rejected, unpriced = [], []
    for (ri, day), c in sorted(claims.items()):
        if c["confirmed"] is not None:                            # a confirmed fact outranks the source, whatever the prices given
            owned.setdefault(ri, []).append((day, c["confirmed"]))
            continue
        m = move(recs[ri]["pieces"], day)
        if m is None:
            unpriced.append((c["label"], day, sorted(c["feed"])))
            continue
        f = _nearest(c["feed"], m)
        took = f if split_plausible(f, m) else None
        if took is not None:
            owned.setdefault(ri, []).append((day, took))
        rejected.extend((c["label"], day, g, m) for g in sorted(c["feed"]) if g != took)
    assign_splits.rejected, assign_splits.unpriced = rejected, unpriced
    for ri, r in enumerate(recs):
        r["splits"] = sorted(owned.get(ri, ()))
    return recs


def label_factor(feed, fixes, label, a, b, px_a, px_b):
    """THE UNITS ACROSS A BOUNDARY INSIDE ONE LABEL: the number a price before it is multiplied by to be read in the units after it -
    every split filed under the label with a < day <= b (from the feed, or a confirmed correction). One split for each date, as
    assign_splits: a confirmed correction outranks the feed's records of its date, and of a date's several factors the one the move
    shows is taken (px_b over px_a). None when there is no price before it."""
    if not px_a:
        return None
    filed = {}
    for when, fac in feed.get(label, ()):
        if a < when <= b:
            filed.setdefault(when, set()).add(fac)
    fx = (fixes or {}).get((label, b))
    if fx is not None and fx["action"] == "join" and fx.get("factor"):
        filed[b] = {float(fx["factor"])}
    f = 1.0
    for fs in filed.values():
        fs = sorted(fs)
        f *= fs[0] if len(fs) == 1 else _nearest(fs, px_b / px_a)
    return f


# ---------------------------------------------------------------- the report ---
def _priced_days(kind):
    """{ticker: [dates]} from the dataset - a READER of the built view, used only to know which sessions each ticker has a price on."""
    import numpy as np
    import dataset_query as dq
    import derivations as dv
    ds = dq._load(); dates = ds["dates"]
    recs = [m for m, _ in dv._pool(ds, "world", dq.FLOOR)] if kind == "world" else ds["recs"]
    out = {}; px_of = {}
    for m in recs:
        px = dq.series(ds, m, "px")
        idx = np.nonzero(~np.isnan(px))[0]
        if len(idx) >= 2:
            dd = [dates[m["first"] + int(i)] for i in idx]; cc = [float(px[int(i)]) for i in idx]
            out[m["t"]] = (dd, cc); px_of[m["t"]] = dict(zip(dd, cc))
    return out, px_of, dates


def report(kind="world"):
    import ingest
    td, px, dates = _priced_days(kind)
    di = {d: i for i, d in enumerate(dates)}
    print("tickers: %d" % len(td), flush=True)
    res, errors = sync(td, ingest.Polygon(), dates, progress=lambda d, n: print("  asked %d of %d tickers" % (d, n), flush=True))
    rows = []
    for t, (_days, segs, bounds) in res.items():
        for b in bounds:
            rows.append((t, b, px[t][b["first"]] / px[t][b["last"]], di[b["first"]] - di[b["last"]]))
    n_cut = sum(1 for r in rows if r[1]["kind"] != "undecided")
    print("\ntickers asked %d, errors %d | tickers holding more than one security: %d | boundaries: %d different company, %d same company new id, %d undecided" % (
        len(res), len(errors), sum(1 for t, (_d, s, _b) in res.items() if len(s) > 1), sum(1 for r in rows if r[1]["kind"] == "different"),
        sum(1 for r in rows if r[1]["kind"] == "same_company"), sum(1 for r in rows if r[1]["kind"] == "undecided")))
    for kind_, title in (("different", "ANOTHER COMPANY TOOK THE TICKER - cut"), ("same_company", "ONE COMPANY, A NEW SECURITY ID - a reverse split or an exchange: cut by default, joined once its ratio is confirmed"), ("undecided", "UNDECIDED - never cut")):
        g = sorted([r for r in rows if r[1]["kind"] == kind_], key=lambda r: -abs(math.log(r[2])))
        print("\n%s (%d)" % (title, len(g)))
        for t, b, x, sess in g[:60]:
            print("  %-6s %s -> %s  %4d sessions  x%-9.3f %-32s -> %s" % (t, b["last"], b["first"], sess, x, (b["before"].get("name") or "?")[:32], (b["after"].get("name") or "?")[:40]))
        if len(g) > 60:
            print("  ... and %d more" % (len(g) - 60))
    if errors:
        print("\nerrors (left for the next pass):", errors[:8])
    return res


# ---------------------------------------------------------------- the rigs ---
class _FakeIdentity:
    """A scripted history: {ticker: [(first date it applies from, answer)]}; counts the calls."""
    def __init__(self, hist):
        self.hist, self.calls, self.asked = hist, 0, []

    def identity(self, ticker, date):
        self.calls += 1
        self.asked.append((ticker, date))
        cur = {}
        for since, ans in self.hist[ticker]:
            if date >= since:
                cur = ans
        return {"composite_figi": cur.get("figi"), "cik": cur.get("cik"), "name": cur.get("name"), "type": "CS"} if cur else {}


def _selftest():
    import datetime as dt
    import scratch
    from pathlib import Path
    fails = []
    def chk(name, cond, got=""):
        print(("PASS  " if cond else "FAIL  ") + name + ("" if cond else "  got " + str(got)))
        if not cond:
            fails.append(name)
    d0 = dt.date(2020, 1, 1); days = [(d0 + dt.timedelta(days=i)).isoformat() for i in range(1000)]
    A = {"figi": "F-A", "cik": "1", "name": "Alpha Corp"}; B = {"figi": "F-B", "cik": "2", "name": "Beta Inc"}; C = {"figi": "F-C", "cik": "3", "name": "Gamma Ltd"}
    def learned(f, t, dd):
        """One ticker asked from nothing and its record made, no gap of it asked about: (segments, boundaries)."""
        asked, memo = {}, {}
        def ask(d):
            if d not in memo:
                memo[d] = answer(f.identity(t, d))
                if memo[d]:
                    asked[d] = memo[d]
            return memo[d]
        ci = {d: i for i, d in enumerate(days)}
        seek(dd, asked, ask, [], ci)
        return segments(dd, runs(asked), [], ci)
    def run(hist, dd=days):
        f = _FakeIdentity({"T": hist})
        s, b = learned(f, "T", dd)
        return s, b, f.calls
    s, b, n = run([(days[0], A)])
    chk("one security: one segment over the whole record, two calls", len(s) == 1 and (s[0]["from"], s[0]["to"]) == (days[0], days[-1]) and b == [] and n == 2, (s, n))
    s, b, n = run([(days[0], A), (days[613], B)])
    chk("another company takes the ticker on day 613: the cut falls exactly between day 612 and 613, kind different, within 2 + 2 x log2(n) calls",
        [(x["from"], x["to"]) for x in s] == [(days[0], days[612]), (days[613], days[-1])] and b[0]["kind"] == "different" and n <= 2 + 2 * 11, (b, n))
    s, b, n = run([(days[0], A), (days[200], B), (days[777], C)])
    chk("three securities in a row: both cuts found at their exact sessions", [(x["from"], x["to"]) for x in s] == [(days[0], days[199]), (days[200], days[776]), (days[777], days[-1])] and [x["id"]["figi"] for x in s] == ["F-A", "F-B", "F-C"], [(x["from"], x["to"]) for x in s])
    gap = days[:400] + days[650:]
    s, b, n = run([(days[0], A), (days[500], B)], gap)
    chk("the change falls inside an absence: the cut sits between the last session before it and the first after", [(x["last"], x["first"]) for x in b] == [(days[399], days[650])], b)
    late = dict(A, figi=None)
    s, b, n = run([(days[0], late), (days[300], A)])
    chk("an id Polygon only assigned later is not a change: one company number, one segment", len(s) == 1 and b == [], (s, b))
    A2 = dict(A, figi="F-A2")
    s, b, n = run([(days[0], A), (days[450], A2)])
    chk("a new id inside ONE company (a reverse split, a bankruptcy exchange): its own kind, same_company - cut by default, joinable once the ratio is a fact",
        len(s) == 2 and b[0]["kind"] == "same_company" and (b[0]["last"], b[0]["first"]) == (days[449], days[450]), b)
    s, b, n = run([(days[0], {}), (days[120], A)])
    chk("the source does not know the ticker for its first 120 sessions: nothing known is not another security - one segment, no boundary, named by what was answered, and the unknown stretch is not searched",
        len(s) == 1 and b == [] and s[0]["id"]["figi"] == "F-A" and n == 2, (s, b, n))
    chk("same(): ids decide; without an id on one side the company number; nothing both name = undecided, whatever the names say",
        same(A, dict(A)) is True and same(A, B) is False and same(late, A) is True and same({"name": "Alpha"}, {"name": "Beta"}) is None and same({"name": "Alpha"}, dict(A)) is None and same({}, A) is None)
    # THE RECORD IS A FUNCTION OF THE ANSWERS HELD: whatever order they came in, and through whatever was made of fewer of them
    Dn, D1, D2 = {"name": "Dept Cap Tr 7.5Pfd"}, {"cik": "7", "name": "Dept Capital Trust I"}, {"cik": "8", "name": "Other Trust"}
    import itertools as _it
    with scratch.block() as td:
        ci_, seen_ = {d: i for i, d in enumerate(days)}, {}
        for what, hist_ in (("a day named without its number between two with it (DDT)", [(days[0], D1), (days[600], Dn), (days[601], D1)]),
                            ("another security for forty sessions, then the first again", [(days[0], A), (days[500], B), (days[540], A)]),
                            ("three securities, the middle one for a day", [(days[0], A), (days[700], B), (days[701], C)]),
                            ("a name alone over a change of number", [(days[0], D1), (days[600], Dn), (days[620], D2)])):
            at_ = [days[k_] for k_ in (0, 300, 599, 600, 601, 999)]
            says_, made_ = {d: answer(_FakeIdentity({"T": hist_}).identity("T", d)) for d in at_}, []
            for n_, order in enumerate(_it.islice(_it.permutations(at_), 0, None, 7)):       # one day after another, the record made and written after each as the ledger's file is
                held_, root = {}, Path(td) / ("%d-%d" % (len(seen_), n_))
                for d in order:
                    held_[d] = says_[d]
                    sg_, bd_ = segments(days, runs(held_), [], ci_)
                    fs.write(root, "T", {"asked": dict(held_), "segments": sg_, "boundaries": bd_, "first": days[0], "last": days[-1]}) if n_ < 3 else None
                made_.append((sg_, bd_))
                if n_ < 3:
                    made_.append(_stood(held(root)["T"], days, [10.0] * len(days), ci_))
            seen_[what] = all(x_ == made_[0] for x_ in made_) and len(made_) > 100
        chk("THE RECORD IS A FUNCTION OF THE ANSWERS HELD: six answers taken in over a hundred orders, each kept as the ledger keeps it, give one record", all(seen_.values()) and len(seen_) == 4, seen_)
        # an updated ledger is the one derived anew over the same answers: asked at three ends as the sessions came, each time by the walk
        root, f_ = Path(td) / "grown", _FakeIdentity({"T": [(days[0], D1), (days[601], Dn), (days[602], D1), (days[800], D2)]})
        for end_ in (602, 700, 1000):
            resolve("T", days[:end_], f_, days, root)
        rec_ = fs.read(root, "T")
        fs.write(Path(td) / "anew", "T", dict(rec_, segments=[{}], boundaries=[]))
        grown_, anew_ = (_stood(held(r_)["T"], days, [10.0] * len(days), ci_) for r_ in (root, Path(td) / "anew"))
        chk("...AN UPDATED LEDGER EQUALS ONE DERIVED ANEW OVER THE SAME ANSWERS, what its file says was made of fewer of them unread: the day without a number cuts nothing, the new number is cut at its day",
            grown_ == anew_ == (rec_["segments"], rec_["boundaries"]) and days[601] in rec_["asked"] and [(x["from"], x["to"]) for x in grown_[0]] == [(days[0], days[799]), (days[800], days[999])], (grown_, anew_))
        sg_, bd_ = segments(days, runs({days[0]: A, days[500]: B, days[999]: A}), [], ci_)
        chk("...and a held answer is never passed over: another security answered between two that agree is in the record", [x["first"] for x in bd_] == [days[500], days[999]], bd_)
        far = days[:600] + days[620:]
        through = (days[599], days[620])
        kept_ = segments(far, runs({days[0]: A, days[999]: A}, [through]), [through], ci_)
        one_, hole = {days[0]: D1, days[999]: D1}, lambda dd: [(x["last"], x["first"]) for x in segments(dd, runs(one_, [through]), [through], ci_)[1]]
        chk("AN ABSENCE THE SOURCE SPOKE OF IS NOT FORGOTTEN WHEN THE STORE'S SESSIONS MOVE: one taken in inside it, or one beside it gone, and it still ends the stretch where the sessions are missing; filled whole, there is none",
            (hole(far), hole(days[:600] + [days[610]] + days[620:]), hole(days[:599] + days[620:]), hole(days[:600] + days[621:]), hole(days[:600] + days[615:]), hole(days))
            == ([through], [(days[610], days[620])], [(days[598], days[620])], [(days[599], days[621])], [(days[599], days[615])], []), (hole(days[:600] + [days[610]] + days[620:]), hole(days)))
        chk("...and that the source did not list it through a gap stays said where one id on both sides ends nothing: the record written and read back tells the same",
            len(kept_[0]) == 1 and _evidence({"boundaries": kept_[1]})[1] == [through], kept_)
        name_at = lambda dd, k_, y_: [x["kind"] for x in segments(dd, runs({days[0]: D1, days[k_]: y_}), [], ci_)[1]]
        chk("A SIDE THAT NAMES NO ID AND NO NUMBER DECIDES NOTHING while the ticker trades every session: another name alone is recorded and cuts nothing; after an absence another name is another security",
            name_at(days, 600, Dn) == ["undecided"] and name_at(days, 600, {"name": "Dept Capital Trust I"}) == [] and name_at(far, 620, Dn) == ["different"], (name_at(days, 600, Dn), name_at(far, 620, Dn)))
    with scratch.block() as td:
        root = Path(td); f = _FakeIdentity({"T": [(days[0], A), (days[613], B)], "U": [(days[0], C)]})
        flat = lambda dd: [10.0] * len(dd)
        r1, e1 = sync({"T": (days, flat(days)), "U": (days[:300], flat(days[:300]))}, f, days, root=root); c1 = f.calls
        r2, e2 = sync({"T": (days, flat(days)), "U": (days[:300], flat(days[:300]))}, f, days, root=root); c2 = f.calls
        chk("the ledger: a second pass over the same sessions asks nothing", not e1 and c2 == c1 and r2["T"][1] == r1["T"][1], (c1, c2))
        files_ = lambda: sorted((p_.name, p_.stat().st_mtime_ns, p_.stat().st_size) for p_ in root.iterdir())
        before_ = files_()
        r3, e3 = sync({"T": (days, flat(days)), "U": (days[:400], flat(days[:400]))}, f, days, root=root); c3 = f.calls
        chk("THE UPKEEP RULE: a hundred new sessions that continue quietly (no session missed, no jump) carry the last segment on WITHOUT a question and WITHOUT A WRITE - the file says the last "
            "session an answer covers, and no file of the ledger moved",
            c3 == c2 and r3["U"][1][-1]["to"] == days[399] and fs.read(root, "U")["last"] == days[299] and files_() == before_, (c2, c3, fs.read(root, "U")["last"]))
        jump = flat(days[:500]); jump[450] = 40.0
        r4, e4 = sync({"U": (days[:500], jump)}, f, days, root=root); c4 = f.calls
        gapd = days[:500] + days[560:600]
        r5, e5 = sync({"U": (gapd, flat(gapd))}, f, days, root=root); c5 = f.calls
        chk("a jump among the new sessions is asked about; so is a reappearance after an absence - and each costs only the new stretch (the settled past is not searched again)",
            0 < c4 - c3 <= 2 and 0 < c5 - c4 <= 2 and len(r5["U"][1]) == 1, (c3, c4, c5))
        held_ = sorted((p_.name, p_.stat().st_mtime_ns, p_.stat().st_size) for p_ in root.iterdir())
        cr = f.calls
        cal_ = days
        quiet_ro = gapd + cal_[600:620]
        jump_ro = gapd + cal_[600:700]; jump_px = flat(jump_ro); jump_px[-20] = 40.0
        r_ro, e_ro = sync({"T": (cal_, flat(cal_)), "U": (quiet_ro, flat(quiet_ro)), "V": (cal_[:50], flat(cal_[:50]))}, None, cal_, root=root, read_only=True)
        r_rb, e_rb = sync({"U": (jump_ro, jump_px)}, None, cal_, root=root, read_only=True)
        chk("READ ONLY, THE LEDGER AS ITS HOLDER KEEPS IT: a process that does not hold the cache asks nothing and writes nothing - a record that reaches the "
            "newest session is read, a quiet continuation is made in memory, and a ticker the ledger does not reach (a jump after its last, or nothing of it) "
            "is BEHIND in words, never taken as held with its newest sessions belonging to no security; every file of the ledger is as it was",
            f.calls == cr and r_ro.get("T", (0, 0))[1] == r2["T"][1] and (r_ro.get("U", (0, 0))[1] or [{}])[-1].get("to") == cal_[619] and "V" not in r_ro
            and [t_ for t_, _w in e_ro] == ["V"] and "U" not in r_rb and e_rb == [("U", BEHIND)] and e_ro[0][1] == BEHIND
            and sorted((p_.name, p_.stat().st_mtime_ns, p_.stat().st_size) for p_ in root.iterdir()) == held_, (f.calls, cr, e_ro, e_rb, r_ro.get("U")))
        # ONLY DUE: U was named on day 599 and W (quiet from its first day) on day 560; 31 quiet sessions later both stand, and nobody asked
        sync({"W": (days[:561], flat(days[:561]))}, f2 := _FakeIdentity({"W": [(days[0], C)], "U": [(days[0], C)], "N": [(days[0], C)]}), days, root=root)
        upto = lambda k_: {"U": (gapd + days[600:k_], flat(gapd + days[600:k_])), "W": (days[:k_], flat(days[:k_]))}
        c_w, said_w, files_w = f2.calls, says(root), files_()
        named_on = {t_: held(root)[t_]["answered"] for t_ in "UW"}
        r6, e6 = sync(upto(631), f2, days[:631], root=root)
        d_30, d_31 = due(upto(630), days[:630], root), due(upto(631), days[:631], root)
        chk("A TICKER ONLY DUE HOLDS NOTHING: past the sweep's days it stands as it was taken, not asked and not written, and due() names it - the longest trusted first, one exactly at the bound not yet",
            not e6 and f2.calls == c_w and sorted(r6) == ["U", "W"] and r6["U"][1][-1]["to"] == days[630] and files_() == files_w and named_on == {"U": days[599], "W": days[560]} and d_30 == ["W"] and d_31 == ["W", "U"], (f2.calls, c_w, e6, named_on, d_30, d_31))
        spent = ask_due(upto(631), f2, days[:631], time.time() - 1, root)
        c_s = f2.calls
        swept = ask_due(upto(631), f2, days[:631], time.time() + 600, root)
        chk("...ASKED ONLY WHILE THE PASS HAS ROOM: no time left, none asked and both still due; with room each is asked one question, its newest session, and is due no more - the source having said the same, "
            "the ledger says what it said", spent == {"due": 2, "asked": 0, "left": 2, "errors": []} and c_s == c_w and swept == {"due": 2, "asked": 2, "left": 0, "errors": []} and f2.calls == c_w + 2
            and f2.asked[-2:] == [("W", days[630]), ("U", days[630])] and due(upto(631), days[:631], root) == [] and says(root) == said_w, (spent, swept, f2.calls - c_w, f2.asked[-2:]))
        f2.hist["U"] = [(days[0], C), (days[640], B)]; f2.hist["W"] = [(days[0], C), (days[640], {})]
        now_ = dt.datetime.now() + dt.timedelta(days=1)
        turned = ask_due(upto(700), f2, days[:700], time.time() + 600, root, now=now_)
        r7, _e7 = sync(upto(700), None, days[:700], root=root, read_only=True)
        again_ = [due(upto(700), days[:700], root, now_ + dt.timedelta(days=x_)) for x_ in (29, 31)]
        chk("...another security named on the newest day is cut at its day, found in the stretch taken on trust, and what the ledger says moved; one the source names nobody for stays as it was, and is "
            "asked again when the sweep's days have passed since it was asked, not at every pass",
            turned["asked"] == 2 and [(x_["from"], x_["to"]) for x_ in r7["U"][1]] == [(days[0], days[639]), (days[640], days[699])] and says(root)["U"] != said_w["U"] and says(root)["W"] == said_w["W"]
            and [(x_["from"], x_["to"]) for x_ in r7["W"][1]] == [(days[0], days[699])] and again_ == [[], ["W"]], (turned, r7["U"][1], again_))
        f2.calls, down = 0, type("Down", (), {"identity": lambda self_, t_, d_: (_ for _ in ()).throw(OSError("the network is down"))})()
        many = {"M%02d" % i_: (days[:100], flat(days[:100])) for i_ in range(80)}
        sync(many, _FakeIdentity({t_: [(days[0], C)] for t_ in many}), days[:100], root=root)
        fell = ask_due({t_: (days[:200], flat(days[:200])) for t_ in many}, down, days[:200], time.time() + 600, root)
        import ingest as ing_
        chk("...and a source that does not answer is not asked through the whole list: the asks stop once it failed that many times running, every ticker still due",
            fell["due"] == fell["left"] == 80 and ing_.ABORT_AFTER <= fell["asked"] == len(fell["errors"]) <= ing_.ABORT_AFTER + PARALLEL, {k_: v_ for k_, v_ in fell.items() if k_ != "errors"})
        sync({"N": (days[:50], flat(days[:50]))}, f3 := _FakeIdentity({"N": [(days[1], C)]}), days[:50], root=root)
        n0_, files_n = f3.calls, files_()
        sync({"N": (days[:60], flat(days[:60]))}, f3, days[:60], root=root)
        chk("A STRETCH THE SOURCE NAMED IS NAMED, though it could not name its first day: the next quiet session asks nothing of it and writes nothing", f3.calls == n0_ and files_() == files_n and held(root)["N"]["answered"] == days[49], (n0_, f3.calls))
        first_, opened = held(root), []
        _TOLD.clear(); _HELD.clear()
        time.sleep(2 * fileio.TICK / 1e9)                                     # a file of the disk's tick is told, never kept
        held(root)
        _TOLD.clear(); _HELD.clear()
        read_was = fs.read
        fs.read = lambda *a_: (opened.append(a_), read_was(*a_))[1]
        try:
            second_ = held(root)
            fs.write(root, "N", dict(read_was(root, "N"), last=days[20]))
            third_ = held(root)
        finally:
            fs.read = read_was
        chk("THE LEDGER'S FILES ARE READ ONCE ON THE MACHINE: a process after another opens none of them and holds the same; one written is opened, alone",
            second_ == first_ and third_["N"]["last"] == days[20] and {a_[1] for a_ in opened} == {"N"}, opened[:5])
    # FROM THE LEDGER TO RECORDS: a market of five labels, by construction.
    #   GP: old Gulf (F-G1) until day 99, nothing for 100 sessions, new Gulf (F-G2) from day 200        -> GP~ + GP
    #   AA: Axo (F-X) until day 149; then from day 300 the security F-AX, which was label AX0 until day 299 -> AA~, and ONE record AX0+AA named AA
    #   BK: one company, its id changes on day 500 with the price continuous (x1.02)                     -> one record
    #   WL: one company, its id changes on day 500 with the price x34                                     -> WL~ + WL
    #   TR: one company, its id changes on day 500, price x13 - and a CONFIRMED 1-for-13 reverse split   -> one record, factor 13 before day 500
    G1 = {"figi": "F-G1", "cik": "10", "name": "Gulf Old"}; G2 = {"figi": "F-G2", "cik": "11", "name": "Gulf New"}
    X = {"figi": "F-X", "cik": "20", "name": "Axo"}; AX = {"figi": "F-AX", "cik": "21", "name": "Axon"}
    K1 = {"figi": "F-K1", "cik": "30", "name": "Black"}; K2 = dict(K1, figi="F-K2")
    W1 = {"figi": "F-W1", "cik": "40", "name": "Whit"}; W2 = dict(W1, figi="F-W2")
    T1 = {"figi": "F-T1", "cik": "50", "name": "Trans"}; T2 = dict(T1, figi="F-T2")
    hist = {"GP": [(days[0], G1), (days[150], G2)], "AA": [(days[0], X), (days[200], AX)], "AX0": [(days[0], AX)],
            "BK": [(days[0], K1), (days[500], K2)], "WL": [(days[0], W1), (days[500], W2)], "TR": [(days[0], T1), (days[500], T2)]}
    td = {"GP": days[:100] + days[200:], "AA": days[:150] + days[300:], "AX0": days[:300], "BK": days, "WL": days, "TR": days}
    f = _FakeIdentity(hist); led = {}
    for t_, dd in td.items():
        led[t_] = (dd,) + learned(f, t_, dd)
    ratio = {"BK": 1.02, "WL": 34.0, "TR": 13.0}
    fixes = {("TR", days[500]): {"ticker": "TR", "first": days[500], "action": "join", "factor": 13, "source": "rig"}}
    by_ratio = lambda t, a, b: {"missed": 0, "ratio": ratio.get(t), "through": None}
    rs = records(led, across=by_ratio, fixes=fixes)
    shape = {r["id"]: [(pc["ticker"], pc["from"], pc["to"]) for pc in r["pieces"]] for r in rs}
    holds = {r["id"]: r["holder"] for r in rs}
    chk("ledger -> records: a reused label is two securities under two ids - the new Gulf holds GP, the old one does not",
        shape.get("GP@" + days[200]) == [("GP", days[200], days[-1])] and shape.get("GP@" + days[0]) == [("GP", days[0], days[99])]
        and holds["GP@" + days[200]] and not holds["GP@" + days[0]], {k: v for k, v in shape.items() if k.startswith("GP")})
    chk("a rename is JOINED by the security id: AX0's history and AA's later history are one security, named by its FIRST ticker; the company that carried AA before is another, not AA's holder",
        shape.get("AX0@" + days[0]) == [("AX0", days[0], days[299]), ("AA", days[300], days[-1])] and shape.get("AA@" + days[0]) == [("AA", days[0], days[149])]
        and holds["AX0@" + days[0]] and not holds["AA@" + days[0]], {k: v for k, v in shape.items() if k.startswith("A")})
    chk("one company, a new id, the price continuous: a reorganisation - ONE record; the same with the price x34: two records; the same with a CONFIRMED 1-for-13 reverse split: one record (its factor is applied with the feed's, by assign_splits)",
        shape.get("BK@" + days[0]) == [("BK", days[0], days[-1])] and shape.get("WL@" + days[500]) == [("WL", days[500], days[-1])] and "WL@" + days[0] in shape
        and shape.get("TR@" + days[0]) == [("TR", days[0], days[-1])], shape)   # the factor itself is applied with the feed's facts (assign_splits); here the correction only says "not a cut"
    chk("the id's anchor is fixed: a piece from before it is named on the anchor's session; a record that ended before it on its own first session",
        permanent_id([{"ticker": "OLD", "from": "2016-03-01", "to": "2019-05-01"}]) == "OLD@" + ID_EPOCH
        and permanent_id([{"ticker": "GONE", "from": "2015-01-05", "to": "2016-02-01"}, {"ticker": "NEW", "from": "2016-02-02", "to": "2017-01-01"}]) == "GONE@2015-01-05")
    try:
        unique_ids([{"id": "X@2020-01-01", "pieces": [{"ticker": "AQ"}]}, {"id": "X@2020-01-01", "pieces": [{"ticker": "BQ"}]}])
        chk("two securities under one id stop the build", False)
    except ValueError as e:
        chk("two securities under one id stop the build, naming both", "AQ" in str(e) and "BQ" in str(e), e)
    # WHEN-ISSUED LINES AND THE RENAME'S HOST (2026-10-08), by construction:
    #   FV: Five (F-F) until day 600; FVVV its when-issued line (same id, "... When Issued") days 300..305; AL: F-F from day 601   -> AL joins FV, FVVV alone
    #   GVw: a spin-off's when-issued line (F-G, Polygon's w) days 100..105; GV (F-G) from day 106                                  -> two records
    #   P1, P2: two lines of one id both ending on day 700; PN (same id) from day 701                                               -> undecided: PN alone
    F = {"figi": "F-F", "cik": "60", "name": "Five Star"}; FW = dict(F, name="Five Star Common Stock When Issued"); G = {"figi": "F-G", "cik": "70", "name": "Vernova"}
    P = {"figi": "F-P", "cik": "80", "name": "Pair"}
    #   XX: Q1 until day 99, another company Q2 from day 100 until 400; Q2 renamed YY from day 401                                -> Q1 (XX, not its holder), Q2 (XX + YY)
    Q1 = {"figi": "F-Q1", "cik": "90", "name": "Quill"}; Q2 = {"figi": "F-Q2", "cik": "91", "name": "Quest"}
    hist2 = {"FV": [(days[0], F)], "FVVV": [(days[0], FW)], "AL": [(days[0], F)], "GVw": [(days[0], G)], "GV": [(days[0], G)], "P1": [(days[0], P)], "P2": [(days[0], P)], "PN": [(days[0], P)],
             "XX": [(days[0], Q1), (days[100], Q2)], "YY": [(days[0], Q2)]}
    td2 = {"FV": days[:601], "FVVV": days[300:306], "AL": days[601:], "GVw": days[100:106], "GV": days[106:], "P1": days[:701], "P2": days[500:701], "PN": days[701:],
           "XX": days[:401], "YY": days[401:]}
    f2 = _FakeIdentity(hist2); led2 = {}
    for t_, dd in td2.items():
        led2[t_] = (dd,) + learned(f2, t_, dd)
    rs2 = records(led2)
    shape2 = {r["id"]: [pc["ticker"] for pc in r["pieces"]] for r in rs2}
    holds2 = {r["id"]: r["holder"] for r in rs2}
    chk("a rename continues the line that traded until it: AL joins FV, never the when-issued line that ended earlier under the same id",
        shape2.get("FV@" + days[0]) == ["FV", "AL"] and shape2.get("FVVV@" + days[300]) == ["FVVV"], shape2)
    chk("a when-issued line is its own security: the spin-off's GVw is not GV's beginning (Polygon's w), FVVV is not Five's (its name)",
        shape2.get("GVw@" + days[100]) == ["GVw"] and shape2.get("GV@" + days[106]) == ["GV"] and when_issued("GVw", {}) and when_issued("FVVV", FW) and not when_issued("GV", G), shape2)
    chk("Polygon's spellings of a when-issued line: When Issued, When-Issued, When issued, When Distributed, a name cut at When I - and Ameriprise's 'Inc Wi' is its own shares",
        all(when_issued("XV", {"name": n}) for n in ("Constellation Energy Corporation Common Stock When-Issued", "Five Star Common Stock When Issued", "Acme When issued",
                                                    "XBiotech Inc. Common Stock When Distributed", "Fortress Class A Common Stock Ex-Distribution When I"))
        and not when_issued("AMP", {"name": "Ameriprise Financial Inc Wi"}) and not when_issued("WHEN", {"name": "When Corp"}))
    chk("two lines of one id ending on the same day: which one continues is not a fact - no join", shape2.get("PN@" + days[701]) == ["PN"], shape2)
    chk("the holder of a ticker is the record that carried it last, by any piece it holds: Quest carried XX until day 400 (then renamed YY), so Quill, which carried XX before, does not hold it",
        shape2.get("XX@" + days[100]) == ["XX", "YY"] and holds2["XX@" + days[100]] and shape2.get("XX@" + days[0]) == ["XX"] and not holds2["XX@" + days[0]], (shape2, holds2))
    chk("every priced session of every label lands in exactly one record, and the ids are unique",
        sorted((pc["ticker"], pc["from"], pc["to"]) for r in rs for pc in r["pieces"]) == sorted(x for t_ in td for x in [(pc["ticker"], pc["from"], pc["to"]) for pc in pieces(t_, td[t_], led[t_][1], led[t_][2], by_ratio, fixes, lambda t, b: True)])
        and len({r["id"] for r in rs}) == len(rs), [r["id"] for r in rs])
    # A CUT IS A POSITION THAT DID NOT CARRY ON, by construction - each ticker another instrument from day 500, the store's evidence across it by hand:
    #   HC: a holding company's new shares (another id, another company number), no session missed, the first session after traded through the last close -> one record
    #   SP: a fund's sponsor changed (another id, another number), the same evidence                                                                 -> one record
    #   BM: the old company renamed BN from day 500 (its id trades on there), the new manager took BM, the price traded through by chance             -> two records
    #   NW: the new instrument traded before as NWX (its id under another ticker before the boundary), the price traded through                       -> two records
    #   EX: an exchange into the new shares at a ratio: the first session never traded at the old close                                              -> two records
    #   HR: the first session's range missed the old close by a hair (its high a hundredth of a percent below)                                        -> two records
    #   GP: a session of the calendar missed across it, the price traded through                                                                    -> two records
    #   SC: one company's new instrument (the same number) with the price x1.2 across it, the first session not trading through                      -> one record, as before
    #   FX: the evidence would join, a confirmed fact says it continues another ticker's line (FXO's)                                                -> FX's two pieces apart, the later FXO's
    #   NF / NO: no session missed, the new line (NF) or the old one (NO) known by a name alone - nothing decides, and a guess is not a fact          -> one record each
    #   RF: a re-formed registrant, the old line known by its company number alone, the new by its instrument id, the ticker trading through       -> one record
    #   RP: the old line known by its company number alone, and the registrant has another line (RPS, a preferred with an instrument id of its own) trading on after it -> two records
    #   CH: the ticker handed to another company: the new line known by its number alone, which traded before as CHX                             -> two records
    #   WI: the new instrument traded before the boundary only as its when-issued line WIw, the price traded through                                 -> one record
    def other(k):
        return {"figi": "F-" + k, "cik": "c" + k, "name": "Company " + k}
    hist3 = {t_: [(days[0], other(t_ + "1")), (days[500], other(t_ + "2"))] for t_ in ("HC", "SP", "EX", "HR", "GP", "FX")}
    hist3["BM"] = [(days[0], other("BM1")), (days[500], other("BM2"))]
    hist3["BN"] = [(days[0], other("BM1"))]
    hist3["NW"] = [(days[0], other("NW1")), (days[500], other("NW2"))]
    hist3["NWX"] = [(days[0], other("NW2"))]
    hist3["SC"] = [(days[0], other("SC1")), (days[500], dict(other("SC2"), cik="cSC1"))]
    hist3["FXO"] = [(days[0], other("FXO"))]
    hist3["NF"] = [(days[0], other("NF1")), (days[500], {"name": "Company NF2"})]
    hist3["NO"] = [(days[0], {"name": "Company NO1"}), (days[500], other("NO2"))]
    hist3["RF"] = [(days[0], {"cik": "cRF1", "name": "Company RF1"}), (days[500], other("RF2"))]
    hist3["RP"] = [(days[0], {"cik": "cRP1", "name": "Company RP1"}), (days[500], other("RP2"))]
    hist3["RPS"] = [(days[0], {"figi": "F-RPS", "cik": "cRP1", "name": "Company RP1 Preferred"})]
    hist3["CH"] = [(days[0], other("CH1")), (days[500], {"cik": "cCH2", "name": "Company CH2"})]
    hist3["CHX"] = [(days[0], {"cik": "cCH2", "name": "Company CH2"})]
    hist3["WI"] = [(days[0], other("WI1")), (days[500], other("WI2"))]
    hist3["WIw"] = [(days[0], dict(other("WI2"), name="Company WI2 When Issued"))]
    td3 = {t_: days[:600] for t_ in ("HC", "SP", "BM", "NW", "EX", "HR", "SC", "FX", "NF", "NO", "WI", "RF", "RP", "CH")}
    td3["GP"] = days[:499] + days[500:600]                         # GP's day 499 not priced: the calendar's session between its last before and first after
    td3.update({"BN": days[500:600], "NWX": days[300:500], "FXO": days[:500], "WIw": days[450:500], "RPS": days[300:600], "CHX": days[300:500]})
    f3 = _FakeIdentity(hist3); led3 = {}
    for t_, dd in td3.items():
        led3[t_] = (dd,) + learned(f3, t_, dd)
    cal3 = {d: i for i, d in enumerate(days)}
    before3, ranges3 = 10.0, {"HC": [(10.4, 9.8)], "SP": [(10.0, 9.9)], "BM": [(10.2, 9.7)], "NW": [(10.3, 9.9)], "EX": [(4.2, 3.9)], "HR": [(10.0 * (1 - 1e-4), 9.6)], "GP": [(10.5, 9.5)], "SC": [(12.4, 11.8)], "FX": [(10.5, 9.5)], "NF": [(10.4, 9.8)], "NO": [(10.4, 9.8)], "WI": [(10.4, 9.8)], "RF": [(10.4, 9.8)], "RP": [(10.4, 9.8)], "CH": [(10.4, 9.8)]}

    def across3(t, a, b):
        sess = ranges3[t]
        return {"missed": cal3[b] - cal3[a] - 1, "ratio": (sess[0][0] + sess[0][1]) / 2 / before3, "through": traded_through(sess, before3)}
    fixes3 = {("FX", days[500]): {"ticker": "FX", "first": days[500], "action": "continues", "of": "FXO", "source": "the rig"}}
    rs3 = records(led3, across=across3, fixes=fixes3)
    shape3 = {r["id"]: [(pc["ticker"], pc["from"], pc["to"]) for pc in r["pieces"]] for r in rs3}
    of3 = {pc["ticker"] + "@" + pc["from"]: r["id"] for r in rs3 for pc in r["pieces"]}
    whole = lambda t_: shape3.get(t_ + "@" + days[0]) == [(t_, days[0], days[599])]
    apart = lambda t_: shape3.get(t_ + "@" + days[0]) == [(t_, days[0], days[499] if t_ != "GP" else days[498])] and (t_ + "@" + days[500]) in shape3
    chk("A FALSE CUT IS JOINED: a holding company's new shares and a fund's new sponsor - another id, another company number - with no session missed and the first session after trading through the last close: one security, its record showing the id the cut would have named",
        whole("HC") and whole("SP") and [r["absorbed"] for r in rs3 if r["id"] == "HC@" + days[0]] == [["HC@" + days[500]]], {k: v for k, v in shape3.items() if k[:2] in ("HC", "SP")})
    chk("A REUSE IS KEPT CUT BY THE INSTRUMENT LIVING ELSEWHERE, however the price fell: the old company trading on under its new name (BM's id as BN), the new one having traded before under another ticker (NW's as NWX)",
        shape3.get("BM@" + days[0]) == [("BM", days[0], days[499]), ("BN", days[500], days[599])] and shape3.get("BM@" + days[500]) == [("BM", days[500], days[599])] and shape3.get("NW@" + days[0]) == [("NW", days[0], days[499])] and of3["BN@" + days[500]] == "BM@" + days[0] and of3["NW@" + days[500]] == of3["NWX@" + days[300]], {k: v for k, v in shape3.items() if k[:2] in ("BM", "BN", "NW")})
    chk("AN EXCHANGE AT A RATIO IS KEPT CUT: the first session after never traded at the last close before", apart("EX"), shape3)
    chk("A HAIR FROM THE CLOSE IS NOT THROUGH IT: the first session's high a hundredth of a percent below the last close - its closes' ratio within any band - stays cut", apart("HR") and not traded_through(ranges3["HR"], before3), shape3)
    chk("A SESSION MISSED ACROSS IT IS NO WITNESS: GP absent on a session of the calendar between, the price through - cut", apart("GP"), shape3)
    chk("ONE COMPANY'S NEW INSTRUMENT IS JOINED AS BEFORE: the same company number, the price x1.2 across it - whole though its first session never traded at the old close", whole("SC") and not traded_through(ranges3["SC"], before3), shape3)
    chk("A CONFIRMED FACT OUTRANKS THE WITNESS: FX's evidence would join, its fact says it continues FXO's line - FX's later piece is FXO's",
        apart("FX") is False and shape3.get("FX@" + days[0]) == [("FX", days[0], days[499])] and of3["FX@" + days[500]] == "FXO@" + days[0], shape3)
    chk("A SIDE THAT NAMES NO ID AND NO NUMBER CUTS NOTHING: none missed, and the new line (NF) or the old one (NO) has a name alone - one record each",
        whole("NF") and whole("NO"), {k: v for k, v in shape3.items() if k[:2] in ("NF", "NO")})
    chk("A RE-FORMED REGISTRANT JOINS BY ITS NUMBER: the old line known by its company number alone, the new by its instrument id, no other line of either on the far side, the ticker trading through - one record",
        whole("RF"), {k: v for k, v in shape3.items() if k[:2] == "RF"})
    chk("A LINE KNOWN BY ITS NUMBER ALONE CANNOT BE TOLD FROM ITS REGISTRANT'S OTHER LINES: the registrant's preferred RPS trades on after the boundary, so RP's old line is not shown to be RP's - cut, RPS its own",
        apart("RP") and shape3.get("RPS@" + days[300]) == [("RPS", days[300], days[599])], {k: v for k, v in shape3.items() if k[:2] == "RP"})
    chk("A TICKER HANDED TO ANOTHER COMPANY IS KEPT CUT: CH's new line, known by its number alone, traded before as CHX - cut",
        apart("CH"), {k: v for k, v in shape3.items() if k[:2] == "CH"})
    chk("A WHEN-ISSUED LINE IS NOT THE INSTRUMENT LIVING ELSEWHERE: WI's new instrument traded before only as WIw, contracts for shares not yet issued - one record, WIw its own",
        whole("WI") and shape3.get("WIw@" + days[450]) == [("WIw", days[450], days[499])], {k: v for k, v in shape3.items() if k[:2] == "WI"})
    # ANOTHER TICKER IS READ AS OF THE BOUNDARY, by its answers nearest that day; A LABEL THAT COMES BACK NEVER LEFT
    def ledger(hist, span):
        ci_ = {d: i for i, d in enumerate(days)}
        return {t_: (span[t_],) + segments(span[t_], runs({days[k_]: x_ for k_, x_ in h_.items()}), [], ci_) for t_, h_ in hist.items()}
    N1, N2, N3 = ({"cik": n_, "name": "Registrant"} for n_ in ("r1", "r2", "r3"))
    thru = lambda t, a, b: {"missed": 0, "ratio": 1.0, "through": True}
    ids_of = lambda led_, **k_: sorted(r["id"] for r in records(led_, across=thru, **k_))
    two = {"RA": days[:600], "RB": days[:600]}
    was_ = ledger({"RA": {0: N1, 499: N1, 500: N2, 599: N2}, "RB": {0: N1, 100: N1, 110: N3, 599: N3}}, two)
    still = ledger({"RA": {0: N1, 499: N1, 500: N2, 599: N2}, "RB": {0: N1, 510: N1, 520: N3, 599: N3}}, two)
    chk("A WITNESS IS READ AS OF THE BOUNDARY: another ticker that carried the old number by an answer of long before, and another since, is no line beside it (BAM beside BN) - one record; one that carries it on the day itself is",
        [x for x in ids_of(was_) if x[:2] == "RA"] == ["RA@" + days[0]] and [x for x in ids_of(still) if x[:2] == "RA"] == ["RA@" + days[0], "RA@" + days[500]], (ids_of(was_), ids_of(still)))
    RA_, one_ = {0: N1, 499: N1, 500: N2, 599: N2}, lambda n_: dict(n_, figi="F-RB")
    beside = {"its number changed long before, its instrument the same": {0: one_(N1), 100: one_(N1), 110: one_(N3), 599: one_(N3)}, "the old number taken only after": {0: one_(N3), 540: one_(N3), 550: one_(N1), 599: one_(N1)},
              "the new number given up before": {0: one_(N2), 400: one_(N2), 410: one_(N3), 599: one_(N3)}}
    got_ = {w_: [x for x in ids_of(ledger({"RA": RA_, "RB": h_}, two)) if x[:2] == "RA"] for w_, h_ in beside.items()}
    chk("...by the other's own nearest answer, where one instrument's number changed while it traded on: before the boundary, after it, either number - none of them is a line beside it on the day", all(x == ["RA@" + days[0]] for x in got_.values()), got_)
    came_ = lambda shown, span: ids_of(ledger({"CB": {0: N1, 499: N1, 500: N2, **shown, 511: N1, 599: N1}, "CO": {0: N1, 599: N1}, "CP": {0: N2, 599: N2}}, {"CB": span, "CO": days[:600], "CP": days[:600]}))
    thin = days[:510] + days[511:600]
    chk("A LABEL THAT COMES BACK NEVER LEFT: a number that changes and changes back is one security though other lines carry both numbers, a session the thin line did not trade changing nothing (CMSpB); "
        "an absence no answer shows it listed through (NEWTI's notes of 2023 and of 2028, one company's), and it is another", [x for x in came_({510: N2}, thin) if x[:2] == "CB"] == ["CB@" + days[0]] and [x for x in came_({}, thin) if x[:2] == "CB"] == ["CB@" + days[0], "CB@" + days[500], "CB@" + days[511]],
        (came_({510: N2}, thin), came_({}, thin)))
    fact_ = {("CB", days[500]): {"ticker": "CB", "first": days[500], "action": "cut", "source": "the rig"}}
    told_ = ids_of(ledger({"CB": {0: N1, 499: N1, 500: N2, 510: N2, 511: N1, 599: N1}}, {"CB": days[:600]}), fixes=fact_)
    chk("A CONFIRMED FACT OUTRANKS A LABEL THAT CAME BACK: a cut inside the stretch stays cut, the boundary no fact speaks of is joined", told_ == ["CB@" + days[0], "CB@" + days[500]], told_)
    O_, V_, Z_ = {"figi": "F-O", "name": "Other"}, {"figi": "F-V", "name": "Volt"}, {"figi": "F-Z", "name": "Volt"}
    joins_ = lambda h_: sorted([pc["ticker"] for pc in r["pieces"]] for r in records(ledger({"OT": {0: O_, 99: O_}, "VO": h_}, {"OT": days[:100], "VO": days[100:600]}), across=thru))
    chk("AN ID THE ANSWERS AROUND IT CONTRADICT JOINS NOTHING: another company's id answered for a day between two of the line's own glues no company to it; an id it begins with, changed for good later, joins",
        joins_({100: V_, 299: V_, 300: O_, 301: V_, 599: V_}) == [["OT"], ["VO"]] and joins_({100: O_, 299: O_, 300: Z_, 599: Z_}) == [["OT", "VO"]], (joins_({100: V_, 299: V_, 300: O_, 301: V_, 599: V_}), joins_({100: O_, 299: O_, 300: Z_, 599: Z_})))
    late_ = ledger({"LA": {0: {"name": "Larch"}, 299: dict(A, name="Larch")}, "LB": {300: {"name": "Larch"}, 599: dict(A, name="Larch")}}, {"LA": days[:300], "LB": days[300:600]})
    chk("A PIECE HOLDS EVERY ID ITS ANSWERS GAVE, not its first answer's alone: a rename is joined by an id the source gave later, and the record is what its newest answers say",
        [[pc["ticker"] for pc in r["pieces"]] for r in records(late_)] == [["LA", "LB"]] and records(late_)[0]["facts"]["figi"] == "F-A", [(r["id"], r["facts"]) for r in records(late_)])
    cut = [(10.1, 10.02), (10.04, 9.97), (9.99, 9.95), (10.0, 9.96)]      # one session cut into four candles; the session's one candle (10.1, 9.95)
    one = [(max(h for h, _l in cut), min(l for _h, l in cut))]
    chk("ONE RULE FOR EVERY CANDLE: a session judged from the session's one candle or from the candles it is cut into gives the same answer at every price - inside, at its high, at its low, a hair outside either end",
        all(traded_through(one, x) == traded_through(cut, x) for x in (10.0, 10.1, 9.95, 10.1 * (1 + 1e-6), 9.95 * (1 - 1e-6), 10.06)) and traded_through(cut, 10.06) and not traded_through(cut, 10.11) and not traded_through([], 10.0))
    try:
        unique_ids([{"id": "X@2020-01-01", "absorbed": [], "pieces": [{"ticker": "AQ"}]}, {"id": "Y@2020-01-01", "absorbed": ["X@2020-01-01"], "pieces": [{"ticker": "BQ"}]}])
        chk("an id a record absorbed names no other record", False)
    except ValueError as e:
        chk("an id a record absorbed names no other record: two records under one id stop the build, naming both", "AQ" in str(e) and "BQ" in str(e), e)
    # SPLITS BY IDENTITY on a RAW store, by construction: five records, the feed keyed by label; `shows` = the move the store's closes make across a split's date (moves_across), keyed by the record's first label - the factor itself where the prices agree, None where no prices lie across it
    jr = [{"pieces": [{"ticker": "NX", "from": "2021-01-04", "to": "2022-03-01"}, {"ticker": "LG", "from": "2022-03-02", "to": "2025-05-30"}]},        # 0: renamed NX -> LG, delisted 2025-05, a 1-for-750 after it left
          {"pieces": [{"ticker": "ETH", "from": "2018-01-02", "to": "2021-08-13"}, {"ticker": "ETD", "from": "2021-08-16", "to": "2026-01-02"}]},      # 1: Ethan Allen, ETH then ETD
          {"pieces": [{"ticker": "ETH", "from": "2024-07-23", "to": "2026-01-02"}]},                                                                       # 2: the Ethereum fund took ETH
          {"pieces": [{"ticker": "VII", "from": "2021-01-04", "to": "2023-12-14"}, {"ticker": "BNZ", "from": "2023-12-15", "to": "2026-08-06"}, {"ticker": "PAR", "from": "2026-08-07", "to": "2026-09-18"}]},   # 3: Banzai, took PAR in Aug 2026
          {"pieces": [{"ticker": "VIA", "from": "2019-12-05", "to": "2022-02-16"}, {"ticker": "PAR", "from": "2022-02-17", "to": "2025-08-06"}]}]      # 4: Paramount, ended 2025-08
    feed = {"NX": [("2021-10-18", 10.0)], "LG": [("2021-10-18", 10.0), ("2023-04-24", 20.0), ("2025-10-28", 750.0)],   # LG lists NX's old split too (the source copies forward)
            "ETH": [("2024-11-20", 10.0)], "BNZ": [("2024-09-19", 50.0), ("2025-07-08", 10.0)], "PAR": [("2026-05-08", 20.0)], "AAPL": [("2020-08-31", 0.25)]}
    shows = {("NX", "2021-10-18"): 10.0, ("NX", "2023-04-24"): 20.0, ("ETH", "2024-11-20"): 10.0, ("VII", "2024-09-19"): 50.0, ("VII", "2025-07-08"): 10.0, ("VII", "2026-05-08"): 20.0, ("BT", "2022-10-17"): 20.0}
    seen = lambda pieces, when: shows.get((pieces[0]["ticker"], when))
    assign_splits(jr, feed, {}, seen)
    sp = lambda i: jr[i]["splits"]
    chk("a renamed record owns the splits of both its labels, each once: its first label re-based by the 1-for-10 (dated inside it) and the 1-for-20 (filed under the later label); the 1-for-750 filed after the record ended changes nothing - no price of it lies after that date - and is reported as unpriced",
        sp(0) == [("2021-10-18", 10.0), ("2023-04-24", 20.0)] and ("LG", "2025-10-28", [750.0]) in assign_splits.unpriced, (sp(0), assign_splits.unpriced))
    chk("a REUSED label: the Ethereum fund's 1-for-10 belongs to the record that carried ETH on its day - Ethan Allen's bars are not touched by it",
        sp(1) == [] and sp(2) == [("2024-11-20", 10.0)], (sp(1), sp(2)))
    jr.append({"pieces": [{"ticker": "BT", "from": "2021-03-26", "to": "2022-10-14"}, {"ticker": "ER", "from": "2022-10-17", "to": "2026-09-21"}]})   # 5: BTX -> ERNA, a 1-for-20 on the rename day filed under the OLD label
    jr.append({"pieces": [{"ticker": "BZ", "from": "2021-03-26", "to": "2025-02-19"}, {"ticker": "BT", "from": "2025-02-20", "to": "2026-09-21"}]})   # 6: another fund took BT two years later
    feed["BT"] = [("2022-10-17", 20.0)]
    assign_splits(jr, feed, {}, seen)
    chk("a split on the day of a rename, filed under the label just given up, belongs to the company that gave it up (the carrier closest in time), not to whoever took the label two years later",
        sp(5) == [("2022-10-17", 20.0)] and sp(6) == [], (sp(5), sp(6)))
    chk("a split filed under a label in the GAP between two carriers goes to the carrier closest in time: Banzai's 1-for-20 of 2026-05, filed under PAR three months before Banzai took it and nine after Paramount left it, re-bases Banzai's earlier bars, never Paramount's",
        sp(3) == [("2024-09-19", 50.0), ("2025-07-08", 10.0), ("2026-05-08", 20.0)] and sp(4) == [], (sp(3), sp(4)))
    chk("a label the dataset never saw is nobody's: AAPL's 4-for-1 is in no record's list", all(("2020-08-31", 0.25) not in r["splits"] for r in jr))
    fixes = {("TR", "2019-12-12"): {"ticker": "TR", "first": "2019-12-12", "action": "join", "factor": 13, "source": "rig"}}
    tr = [{"pieces": [{"ticker": "TR", "from": "2018-01-02", "to": "2021-03-04"}]}]
    assign_splits(tr, {"TR": [("2019-12-12", 13.0)]}, fixes, lambda pieces, when: 13.6)
    chk("a confirmed correction is one more fact, and the feed's copy of the same split is the same split", tr[0]["splits"] == [("2019-12-12", 13.0)], tr[0]["splits"])
    # THE GUARD: of a date's records the one the prices show, when they agree with it; a date with no prices across it holds no split; a confirmed fact outranks the source
    g = [{"pieces": [{"ticker": "TOT", "from": "2018-01-02", "to": "2021-06-10"}, {"ticker": "TTE", "from": "2021-06-11", "to": "2026-09-21"}]}, {"pieces": [{"ticker": "AAPL", "from": "2018-01-02", "to": "2026-09-21"}]}]
    gfeed = {"TTE": [("2019-03-15", 1 / 91.625), ("2017-12-15", 88.33 / 89.33), ("2023-01-05", 0.2)], "AAPL": [("2020-08-31", 0.25)]}
    ratios = {("TOT", "2019-03-15"): 57.82 / 58.37, ("TOT", "2017-12-15"): 0.99, ("TOT", "2023-01-05"): None, ("AAPL", "2020-08-31"): 129.04 / 499.23}
    assign_splits(g, gfeed, {}, lambda pieces, when: ratios.get((pieces[0]["ticker"], when)))
    chk("the guard: TotalEnergies' '1-for-91.6' with the price unmoved is REJECTED and reported; its 1 % scrip record (too small to see) kept; a split in a gap with no price after it is NOT applied and reported as unpriced; AAPL's 4-for-1 with the price quartered is kept",
        g[0]["splits"] == [("2017-12-15", 88.33 / 89.33)] and g[1]["splits"] == [("2020-08-31", 0.25)] and assign_splits.rejected == [("TTE", "2019-03-15", 1 / 91.625, 57.82 / 58.37)]
        and assign_splits.unpriced == [("TTE", "2023-01-05", [0.2])], (g[0]["splits"], assign_splits.rejected, assign_splits.unpriced))
    assign_splits(tr, {"TR": [("2019-12-12", 13.0)]}, fixes, lambda pieces, when: 1.0)
    chk("a confirmed correction is never rejected, even when the prices given would contradict it", tr[0]["splits"] == [("2019-12-12", 13.0)] and assign_splits.rejected == [])
    assign_splits(tr, {"TR": [("2019-12-12", 13.0), ("2019-12-12", 0.5)]}, fixes, lambda pieces, when: 1.0)
    chk("a confirmed correction outranks every record the feed holds for its date: one split, its factor", tr[0]["splits"] == [("2019-12-12", 13.0)] and assign_splits.rejected == [], (tr[0]["splits"], assign_splits.rejected))
    chk("split_plausible by hand: a 1-for-13 shown as x13.6 yes, as x1.01 no; a 4-for-1 shown as /3.9 yes, as x4 (the wrong way) no; a 1 % scrip is not judged",
        split_plausible(13.0, 13.6) and not split_plausible(13.0, 1.01) and split_plausible(0.25, 1 / 3.9) and not split_plausible(0.25, 4.0) and split_plausible(0.99, 5.0))
    # A SPLIT IS BORN WHEN IT EXECUTES (found on SNDK): the store by construction, its closes as traded at $880 through the
    # session before the split's date; the feed lists a 1-for-8 and a 1-for-9 for that date. Today the store holds no session of it.
    import numpy as _np
    ses = ["2026-11-02", "2026-11-03", "2026-11-04", "2026-11-05", "2026-11-06", "2026-11-09", "2026-11-10", "2026-11-11", "2026-11-12"]
    sfeed = {"SN": [("2026-11-12", 1 / 8), ("2026-11-12", 1 / 9)]}
    today = [{"pieces": [{"ticker": "SN", "from": "2026-11-02", "to": "2026-11-11"}]}]
    assign_splits(today, sfeed, {}, moves_across(ses[:8], {"SN": (_np.arange(8), _np.full(8, 880.0))}))
    chk("today: a split dated tomorrow, listed twice, changes nothing - no price lies after its date - and both records are reported as unpriced",
        today[0]["splits"] == [] and assign_splits.unpriced == [("SN", "2026-11-12", [1 / 9, 1 / 8])], (today[0]["splits"], assign_splits.unpriced))
    for close, want in ((110.0, 1 / 8), (96.5, 1 / 9), (880.0, None)):
        tm = [{"pieces": [{"ticker": "SN", "from": "2026-11-02", "to": "2026-11-12"}]}]
        assign_splits(tm, sfeed, {}, moves_across(ses, {"SN": (_np.arange(9), _np.array([880.0] * 8 + [close]))}))
        chk(f"tomorrow, its session in the store at ${close:g}: ONE split on the date - {'none: the price did not move' if want is None else 'the 1-for-%d the move shows' % round(1 / want)} - and the other record reported",
            tm[0]["splits"] == ([] if want is None else [("2026-11-12", want)]) and assign_splits.unpriced == [] and len(assign_splits.rejected) == (2 if want is None else 1),
            (tm[0]["splits"], assign_splits.rejected))
    pairs = [{"pieces": [{"ticker": "PM", "from": "2026-11-02", "to": "2026-11-12"}]}, {"pieces": [{"ticker": "HG", "from": "2026-11-02", "to": "2026-11-12"}]}]
    assign_splits(pairs, {"PM": [("2026-11-06", 1 / 5000), ("2026-11-06", 5000.0)], "HG": [("2026-11-06", 0.05), ("2026-11-06", 65.0)]}, {},
                  moves_across(ses, {"PM": (_np.arange(9), _np.full(9, 2.39)), "HG": (_np.arange(9), _np.array([0.0899] * 4 + [4.27] * 5))}))
    chk("two records on one date: a pair that cancels (a 1-for-5000 and a 5000-for-1) with the price unmoved is no split; a 20-for-1 and a 1-for-65 the price shows as x47.5 is the 1-for-65 (PMD 2024-12-04, HUGE 2024-08-15)",
        pairs[0]["splits"] == [] and pairs[1]["splits"] == [("2026-11-06", 65.0)], (pairs[0]["splits"], pairs[1]["splits"]))
    late = [{"pieces": [{"ticker": "LT", "from": "2026-11-05", "to": "2026-11-12"}]}]
    assign_splits(late, {"LT": [("2026-11-03", 10.0)]}, {}, moves_across(ses, {"LT": (_np.arange(3, 9), _np.full(6, 5.0))}))
    chk("a split dated before the record's first session changes nothing: no price lies before it", late[0]["splits"] == [] and assign_splits.unpriced == [("LT", "2026-11-03", [10.0])], (late[0]["splits"], assign_splits.unpriced))
    mv = moves_across(ses, {"A": (_np.array([0, 1, 7, 8]), _np.array([4.0, 0.0, 2.0, 3.0])), "B": (_np.array([2, 3]), _np.array([9.0, 6.0])), "C": (_np.array([3, 4, 5]), _np.array([5.0, 10.0, 40.0]))})
    one = [{"ticker": "A", "from": "2026-11-02", "to": "2026-11-12"}]
    two = [{"ticker": "A", "from": "2026-11-02", "to": "2026-11-03"}, {"ticker": "B", "from": "2026-11-04", "to": "2026-11-12"}]
    chk("moves_across by hand: across a gap the last close before over the first on or after, whatever lies between ($2 / $4: a zero close is no price); a date with no session reads as the next session (2026-11-07, a Saturday: $40 on 2026-11-09 over $10 on 2026-11-06); a renamed record reads across its labels ($9 / $4), each label's closes inside its own piece only (A's after 2026-11-03 unread); none after the last close",
        mv(one, "2026-11-11") == 0.5 and mv(one, "2026-11-12") == 1.5 and mv([{"ticker": "C", "from": "2026-11-05", "to": "2026-11-12"}], "2026-11-07") == 4.0 and mv([{"ticker": "C", "from": "2026-11-05", "to": "2026-11-12"}], "2026-11-06") == 2.0 and mv(two, "2026-11-04") == 9.0 / 4.0 and mv(two, "2026-11-06") is None and mv(one, "2026-11-13") is None,
        (mv(one, "2026-11-11"), mv(one, "2026-11-12"), mv([{"ticker": "C", "from": "2026-11-05", "to": "2026-11-12"}], "2026-11-07"), mv(two, "2026-11-04"), mv(two, "2026-11-06"), mv(one, "2026-11-13")))
    chk("the units across a boundary read the splits: TR's raw close 0.165 before its 1-for-13 is $2.145 in the units after it, so 2.25 after reads as x1.05, not x13.6; a confirmed correction outranks the feed's record of its date (not x169)",
        label_factor({"TR": [("2019-12-12", 13.0)]}, {}, "TR", "2019-12-11", "2019-12-12", 0.165, 2.25) == 13.0 and label_factor({}, fixes, "TR", "2019-12-11", "2019-12-12", 0.165, 2.25) == 13.0
        and label_factor({"TR": [("2019-12-12", 13.0)]}, fixes, "TR", "2019-12-11", "2019-12-12", 0.165, 2.25) == 13.0)
    chk("the units take one split for each date: of a 1-for-8 and a 1-for-9 the one the move shows ($880 -> $110: x1.0, not x0.0139)",
        abs(label_factor(sfeed, {}, "SN", "2026-11-11", "2026-11-12", 880.0, 110.0) - 0.125) < 1e-12, label_factor(sfeed, {}, "SN", "2026-11-11", "2026-11-12", 880.0, 110.0))
    bad = 0
    import json as _j
    with scratch.block() as td2:
        for row in ({"ticker": "X", "first": "2020-01-01", "action": "join", "source": "s"}, {"ticker": "X", "first": "2020-01-01", "action": "guess", "factor": 2, "source": "s"}, {"ticker": "X", "first": "2020-01-01", "action": "join", "factor": 2}):
            pth = Path(td2) / "c.json"; pth.write_text(_j.dumps([row]))
            try:
                corrections(pth)
            except ValueError:
                bad += 1
    chk("the corrections file is loud: a join without a factor, an unknown action, a fact without its source - each refused", bad == 3, bad)
    # THE IDENTITY FIX (2026-11-04), each case from a real one: SATS, FISV, SMCI, II-VI, CAPA, BIIB
    def resolved(hist, priced, cal=days):
        with scratch.block() as td_:
            f_ = _FakeIdentity(hist)
            got = {t: resolve(t, dd, f_, cal, Path(td_)) for t, dd in priced.items()}
            return {t: (priced[t], sg, bd) for t, (sg, bd) in got.items()}, f_.calls, {t: fs.read(Path(td_), t) for t in priced}
    EC = {"figi": "F-EC", "cik": "1415404", "name": "EchoStar"}; ST = {"figi": None, "cik": "1920406", "name": "Strive Preferred"}
    with scratch.block() as td:
        root = Path(td)
        f = _FakeIdentity({"SATS": [(days[0], EC), (days[100], {})]})
        gapped = days[:100] + days[182:220]
        r1, e1 = sync({"SATS": (gapped, [10.0] * len(gapped))}, f, days[:220], root=root)
        chk("AN EMPTY ANSWER IS NOT A FACT: the ledger keeps none", not e1 and all(v for v in fs.read(root, "SATS")["asked"].values()) and fs.read(root, "SATS")["asked"], fs.read(root, "SATS")["asked"])
        chk("...and the stretch the source cannot name, after a gap where it lists nothing, is not glued on: its own segment", [(x["from"], x["to"]) for x in r1["SATS"][1]] == [(days[0], days[99]), (days[182], days[219])] and not r1["SATS"][1][1]["id"], r1["SATS"][1])
        f.hist["SATS"] = [(days[0], EC), (days[100], {}), (days[182], ST)]
        c0, known_ = f.calls, set(fs.read(root, "SATS")["asked"])
        r2, e2 = sync({"SATS": (gapped, [10.0] * len(gapped))}, f, days[:220], root=root)
        chk("...and a ticker trading now whose newest stretch the source could not name is asked again at the next pass, the new answer standing, with no other question repeated that had an answer", not e2 and r2["SATS"][1][1]["id"].get("cik") == "1920406" and f.calls - c0 <= 2 + math.ceil(math.log2(len(gapped) - 99)) and not any(d_ in known_ for _t, d_ in f.asked[c0:]) and [b["kind"] for b in r2["SATS"][2]] == ["unlisted"], (f.calls - c0, r2["SATS"]))
    FR = {"figi": "F-SM", "cik": "1375365", "name": "Super Micro"}
    led_, calls_, _ = resolved({"SMCI": [(days[0], FR), (days[50], {}), (days[150], FR)]}, {"SMCI": days[:50] + days[150:200]})
    chk("A GAP THE REFERENCE DOES NOT LIST, THE SAME ID ON BOTH SIDES: one security, off the exchange and back (SMCI), and it asks nothing beyond the walk's two", len(led_["SMCI"][1]) == 1 and led_["SMCI"][2] == [] and calls_ == 2, (led_["SMCI"][1], calls_))
    IV = {"figi": "F-II", "cik": "820318", "name": "II-VI Inc"}; PF = {"figi": None, "cik": "820318", "name": "Coherent 6% Preferred"}
    SB = {"figi": "F-NEW", "cik": "820318", "name": "An ETF on the old ticker"}
    led_, _c, _r = resolved({"BCOR": [(days[0], IV), (days[50], {}), (days[150], SB)]}, {"BCOR": days[:50] + days[150:200]})
    chk("ANOTHER ID ACROSS A GAP THE REFERENCE DOES NOT LIST, THE SAME STICKY NUMBER: a new record, never one company's new shares (BCOR's ETF on Blucora's, the price within x1.5 by chance)", [b["kind"] for b in led_["BCOR"][2]] == ["unlisted"], led_["BCOR"][2])
    led_, _c, _r = resolved({"IIVI": [(days[0], IV), (days[50], {}), (days[150], PF)]}, {"IIVI": days[:50] + days[150:200]})
    chk("A GAP THE REFERENCE DOES NOT LIST, NO ID TO PROVE IT, THE SAME COMPANY NUMBER: a new record (II-VI's common and its preferred; the number names a company, and sticks to a ticker: CAPA's ETF answers with its SPAC's)", [b["kind"] for b in led_["IIVI"][2]] == ["unlisted"] and [x["from"] for x in led_["IIVI"][1]] == [days[0], days[150]], led_["IIVI"])
    led_, _c, _r = resolved({"BACK": [(days[0], D1), (days[50], {}), (days[150], D2), (days[170], D1)]}, {"BACK": days[:50] + days[150:250]})
    chk("WHAT A GAP'S ANSWERS SHOWED IS PLACED TOO: the first and the newest session name one security, the session after the gap another - where that one ended is asked until its own day", [x["first"] for x in led_["BACK"][2]] == [days[150], days[170]], led_["BACK"][2])
    TH = {"figi": None, "cik": "77", "name": "Thin Warrant"}
    led_, calls_, _r = resolved({"THIN": [(days[0], TH)]}, {"THIN": days[:50] + days[53:90] + days[91:100]})
    chk("A GAP THE TICKER STAYED LISTED THROUGH ends nothing, with or without an id (a halt, a thin name): one segment; one question at each end of a gap, one for a gap of one", len(led_["THIN"][1]) == 1 and led_["THIN"][2] == [] and calls_ == 2 + 2 + 1, (led_["THIN"], calls_))
    led_, calls_, _r = resolved({"BIIB": [(days[0], A)]}, {"BIIB": days[:50] + days[51:100]})
    chk("...and two ids that agree around a gap ask nothing more (BIIB's halt)", len(led_["BIIB"][1]) == 1 and calls_ == 2, (led_["BIIB"], calls_))
    led_, calls_, _r = resolved({"ATEST": [(days[0], {})]}, {"ATEST": days[:50] + days[60:90]})
    chk("both ends unknown to the source, a vendor's test ticker, is one stretch of not-knowing: no cut is placed in it", len(led_["ATEST"][1]) == 1 and led_["ATEST"][2] == [], led_["ATEST"])
    FV = {"figi": "F-FV", "cik": "798354", "name": "Fiserv"}
    hist_ = {"FISV": [(days[0], FV), (days[100], {}), (days[300], FV)], "FI": [(days[100], FV), (days[300], {})]}
    led_, _c, _r = resolved(hist_, {"FISV": days[:100] + days[300:400], "FI": days[100:300]})
    rs_ = records(led_)
    chk("A RENAME AND BACK: FISV, FI, FISV with one id is one record under its first id, its labels in order; FI's own id is gone", [r["id"] for r in rs_] == ["FISV@" + max(days[0], ID_EPOCH)] and [pc["ticker"] for pc in rs_[0]["pieces"]] == ["FISV", "FI", "FISV"] and rs_[0]["holder"], [(r["id"], r["pieces"]) for r in rs_])
    hist_ = {"GSK": [(days[0], A), (days[50], {}), (days[53], A)], "GSKw": [(days[50], A), (days[53], {})]}
    led_, _c, _r = resolved(hist_, {"GSK": days[:50] + days[53:100], "GSKw": days[50:53]})
    chk("a when-issued line inside a gap, under the same id, cuts nothing: the shares stay one record and the line its own", sorted([pc["ticker"] for pc in r["pieces"]] for r in records(led_)) == [["GSK"], ["GSKw"]], [(r["id"], r["pieces"]) for r in records(led_)])
    hist_ = {"PAR": [(days[0], A)], "SIDE": [(days[0], A)]}
    led_, _c, _r = resolved(hist_, {"PAR": days[:50] + days[60:100], "SIDE": days[:100]})
    chk("two listings of one id that priced at the same time stay apart, a gap in one of them changing nothing", len(records(led_)) == 2 and all(len(r["pieces"]) == 1 for r in records(led_)), [(r["id"], r["pieces"]) for r in records(led_)])
    hist_ = {"IIVI": [(days[0], IV), (days[50], {}), (days[150], PF)], "IIVIP": [(days[20], PF), (days[150], {})], "COHR": [(days[51], IV)]}
    led_, _c, _r = resolved(hist_, {"IIVI": days[:50] + days[150:200], "IIVIP": days[20:150], "COHR": days[51:300]})
    rs_ = records(led_, fixes={("IIVI", days[150]): {"ticker": "IIVI", "first": days[150], "action": "continues", "of": "IIVIP", "source": "the rig"}})
    chk("II-VI WHOLE: the common runs on as COHR by its id; the preferred is its own record, IIVIP then IIVI, joined by hand since no id can", sorted([pc["ticker"] for pc in r["pieces"]] for r in rs_) == [["IIVI", "COHR"], ["IIVIP", "IIVI"]], [(r["id"], [pc["ticker"] for pc in r["pieces"]]) for r in rs_])
    print("RESULT: " + ("ALL PASS" if not fails else "%d FAILURES: %s" % (len(fails), fails)))
    return not fails


if __name__ == "__main__":
    if "--selftest" in sys.argv:
        sys.exit(0 if _selftest() else 1)
    if "--report" in sys.argv:
        k = sys.argv[sys.argv.index("--report") + 1] if len(sys.argv) > sys.argv.index("--report") + 1 else "world"
        report(k)
