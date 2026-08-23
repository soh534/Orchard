"""THE COLD RIG — the app, end to end, on a machine that has nothing, asserting it REFUSES or SAYS SO
rather than rendering zeros.

WHY THIS EXISTS (2026-08-19, the laptop): parity 133/133 and selftest 41/41 passed GREEN on a machine where
six of seven views were dead - the treemap empty, co-move empty, the expanded universe silently amputated,
and the "largest market cap" strategy reporting ~0.00% over 8.6 years as though it were a bad strategy.
Every rig passed because every rig BUILDS ITS OWN universe with the facts present (comove's rig hands each
name shares=1e6), so no rig could ever meet the failure that shipped: a fact that is simply not there.

This rig meets it. It runs in a temp ORCHARD_LOCAL with a FAKE fetcher (no network, no key, the real store
untouched), and it asserts the two shapes that matter:

  A. NOTHING AT ALL          the builder REFUSES (StoreIncomplete) instead of writing an empty dataset; the
                             dataset reader RAISES instead of serving zeros; the status is not "current".
  B. PRICES, NO FACTS        the exact configuration that shipped: the dataset builds (prices are complete)
                             but no name has a share count, a type or a name. Every consumer must be HONEST:
                             market cap is NULL - never 0.0 - the manifest COUNTS the missing records, the
                             co-move gate REPORTS how many it excluded, the top-cap strategy REPORTS its
                             exclusion instead of silently holding cash, the expanded universe is EMPTY BY A
                             STATED GATE, and the derived status is NOT "current" while facts are missing.
  C. FACTS LAND              the same calls then produce real numbers - so A/B are testing absence, not a
                             broken rig.

Run: python cold_rig.py   (a few seconds; nothing outside the temp dir is read or written except the
git-tracked S&P CSVs, which are copied in read-only).
"""

import os
import shutil
import sys
import tempfile

_ROOT = tempfile.mkdtemp(prefix="orchard-cold-")
os.environ["ORCHARD_LOCAL"] = _ROOT                     # BEFORE the first paths import: every store, the dataset and every derived cache live under here
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))                       # app/ (refresh)
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "library"))   # the library it exercises

import datetime as dt                                   # noqa: E402
import json                                             # noqa: E402
from pathlib import Path                                # noqa: E402

import build_dataset                                    # noqa: E402
import factstore as fs                                  # noqa: E402
import ingest                                           # noqa: E402
import paths                                            # noqa: E402

FAILS = []


def check(ok, what, note=""):
    print(f"  {'ok  ' if ok else 'FAIL'}  {what}" + (f"   [{note}]" if note else ""))
    if not ok:
        FAILS.append(what)


def _fresh_modules():
    """Drop the viz modules' dataset caches between phases (they memoize per dataset mtime; a rig that
    rebuilds the dataset twice in one process must not read the first build's memo)."""
    for m in ("dataset_query", "derivations", "strategy", "strategy_wild", "comove"):
        sys.modules.pop(m, None)


def main():
    S = [f"2020-01-{d:02d}" for d in (2, 3, 6, 7, 8, 9, 10, 13, 14, 15, 16, 17)]
    now = dt.datetime(2020, 1, 17, 18, 0, 0)
    tgt = dt.date(2020, 1, 17)
    print(f"cold rig in {_ROOT}")

    # ---------------------------------------------------------------- A. nothing at all
    print("\nA. an empty machine")
    import sp500_universe as spu
    try:
        spu.universe()
        check(False, "a reader that arrives before the membership mirror fails loudly")
    except RuntimeError as e:
        check("ensure_members_mirror" in str(e), "a reader that arrives before the membership mirror fails loudly",
              "and names its writer")
    ingest.ensure_members_mirror()                               # what every launch does first (refresh.main)
    check((paths.MEMBERS / "sp500_members.csv").exists() and spu.universe(), "the mirror lands and the universe reads")
    import dataset_query as dq
    try:
        ingest.sessions()
        check(False, "ingest.sessions() refuses an empty store")
    except ingest.StoreIncomplete:
        check(True, "ingest.sessions() refuses an empty store")
    try:
        build_dataset.build()
        check(False, "the builder refuses to build over an empty store")
    except ingest.StoreIncomplete:
        check(True, "the builder refuses to build over an empty store")
    check(not paths.DATASET_BIN.exists(), "no dataset was written", "a refusal must leave nothing behind")
    try:
        dq._load()
        check(False, "the dataset reader raises when there is no dataset")
    except Exception:
        check(True, "the dataset reader raises when there is no dataset")
    import refresh
    st = refresh.status()
    check(st["state"] != "current", "the status is not 'current' on an empty machine", f"state={st['state']}")

    # ---------------------------------------------------------------- B. prices, no facts
    print("\nB. prices complete, NOT ONE reference fact (the configuration that shipped green)")
    fk = ingest._Fake(S)
    rep = ingest.sync(root=paths.DAYS, fetch=fk, now=now, target=tgt)
    check(rep["missing"] == 0 and rep["present"] == len(S), "the fake store completed", f"{rep['present']} sessions")
    shutil.rmtree(paths.REF, ignore_errors=True)                 # the sync's facts step fetched them from the fake: take them away again - THIS is the cold-machine shape
    paths.REF.mkdir(parents=True, exist_ok=True)
    _fresh_modules()
    r = build_dataset.build()
    import dataset_query as dq                                   # noqa: F811  (re-imported against the new dataset)
    import derivations as dv
    import comove
    import strategy as E
    cov = r["coverage"]
    ds = dq._load()
    N = len(ds["dates"])
    check(cov["missing_ref"] == len(ds["recs"]) and cov["shares"] == 0 and cov["type"] == 0,
          "the build COUNTS every missing reference record", f"missing_ref={cov['missing_ref']} shares={cov['shares']} type={cov['type']}")
    check(all(m.get("shares") is None and m.get("name") is None and m.get("type") is None for m in ds["recs"]),
          "an unknown fact is None in the view - never 0, never the ticker")
    caps = dv.compute("marketcap", "full", 0.0, N - 1, 5)
    zeros = [t for t, v in caps.items() if v == 0]
    check(caps and all(v is None for v in caps.values()),
          "MARKET CAP IS NULL WITHOUT A SHARE COUNT - never 0.0", f"{len(caps)} names, {len(zeros)} zeros")
    U = E.universe("full", 0.0)
    U["_notes"] = []
    bt = E.backtest(U, E.normalize({"strategy": "topcap", "W": 5, "a": 0, "b": N - 1, "momN": 20, "momVol": True}))
    held = {h for h in bt["held"] if isinstance(h, str)}
    check(bool(U["_notes"]) and any("share count" in n for n in U["_notes"]),
          "the top-cap strategy REPORTS that it excluded every name", f"notes={U['_notes']}")
    check(held <= {E.CASH}, "...and holds cash rather than ranking by a missing number", f"held={sorted(held)}")
    stc = comove.structure(U, 0, N - 1)
    check(stc["M"] == 0 and stc["excluded"]["noshares"] > 0,
          "co-move REPORTS how many names it excluded for want of a share count", f"M={stc['M']} excluded={stc['excluded']}")
    exp = json.loads(dq.members("expanded", 50e6))
    check(len(exp["members"]) == 0, "the expanded universe is empty by its stated type gate, not silently partial",
          f"{len(exp['members'])} members")
    fst = ingest.facts_status()
    st = refresh.status()
    check(fst["missing"] == fst["expected"] and fst["expected"] > 0, "the facts status counts the whole gap",
          f"{fst['missing']} of {fst['expected']}")
    check(st["state"] != "current", "THE STATUS IS NOT 'current' WHILE FACTS ARE MISSING", f"state={st['state']} note={st['note'][:60]}")
    check(st["facts"]["missing"] == st["facts"]["expected"] > 0, "...and the derived status CARRIES the whole facts gap",
          f"facts {st['facts']['present']}/{st['facts']['expected']}")

    # ---------------------------------------------------------------- C. the facts land
    print("\nC. the facts land (so A and B were testing absence, not a broken rig)")
    ingest.sync(root=paths.DAYS, fetch=fk, now=now + dt.timedelta(seconds=ingest.CAL_COOLDOWN + 1), target=tgt)
    check(ingest.facts_status()["missing"] == 0, "the facts store completes")
    _fresh_modules()
    build_dataset.build()
    import dataset_query as dq                                   # noqa: F811
    import derivations as dv                                     # noqa: F811
    import comove                                                # noqa: F811
    import strategy as E                                         # noqa: F811
    ds = dq._load()
    caps = dv.compute("marketcap", "full", 0.0, len(ds["dates"]) - 1, 5)
    live = {t: v for t, v in caps.items() if v}
    check(len(live) >= 4 and all(v > 0 for v in live.values()), "market cap is a real number once shares exist", f"{len(live)} priced")
    U = E.universe("full", 0.0)
    U["_notes"] = []
    bt = E.backtest(U, E.normalize({"strategy": "topcap", "W": 5, "a": 0, "b": len(ds["dates"]) - 1, "momN": 20, "momVol": True}))
    held = {h for h in bt["held"] if isinstance(h, str) and h != E.CASH}
    check(bool(held), "the top-cap strategy holds a real name once share counts exist", f"held={sorted(held)}")
    stc = comove.structure(U, 0, len(ds["dates"]) - 1)   # M itself is NOT asserted: co-move needs >=40 observations in the window to correlate honestly and this toy store has 12 sessions — that gate is CORRECT behaviour. What discriminates absence from presence is the exclusion count.
    check(stc["excluded"]["noshares"] <= 1, "co-move's share-count exclusion shrinks to the genuinely-unknown name",
          f"noshares={stc['excluded']['noshares']} (was every name) · M={stc['M']} under the >=40-observation gate")

    # ---------------------------------------------------------------- the store contract's terminal state
    print("\nD. the fact-store contract (a source that will never answer)")
    from paths import QUARTERS
    fs.write_absent(QUARTERS, "DEADCO", "edgar-404", {"q": []})
    check(fs.status(QUARTERS, ["DEADCO"])["missing"] == 0,
          "a stored ABSENCE counts as present, so a store whose rest can never be served COMPLETES")
    check(fs.is_absent(fs.read(QUARTERS, "DEADCO")) and fs.read(QUARTERS, "DEADCO")["fetched"],
          "...and it is stamped and recognisable, so a reader can say WHY the name is empty")

    print("\ncold rig:", "PASS" if not FAILS else f"FAIL ({len(FAILS)}): " + " | ".join(FAILS))
    return not FAILS


if __name__ == "__main__":
    try:
        ok = main()
    finally:
        shutil.rmtree(_ROOT, ignore_errors=True)
    sys.exit(0 if ok else 1)
