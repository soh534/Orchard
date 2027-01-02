"""THE COLD RIG — the app, end to end, on a machine that has nothing, asserting it REFUSES or SAYS SO
rather than rendering zeros.

WHY THIS EXISTS (2026-08-19, a cold machine): parity 133/133 and selftest 41/41 passed GREEN on a machine where
six of seven views were dead - the treemap empty, co-move empty, the expanded universe silently amputated,
and the "largest market cap" strategy reporting ~0.00% over 8.6 years as though it were a bad strategy.
Every rig passed because every rig BUILDS ITS OWN universe with the facts present (comove's rig hands each
name shares=1e6), so no rig could ever meet the failure that shipped: a fact that is simply not there.

This rig meets it. It runs on a machine of its own (rig_runs.hand_machine) with a FAKE fetcher (no network, no
key, the real store out of reach whoever starts it), and it asserts the two shapes that matter:

  A. NOTHING AT ALL          the builder REFUSES (StoreIncomplete) instead of writing an empty dataset; the
                             dataset reader RAISES instead of serving zeros; the status is not "current".
  B. PRICES, NO FACTS        the exact configuration that shipped: the dataset builds (prices are complete)
                             but no name has a share count, a type or a name. Every consumer must be HONEST:
                             market cap is NULL - never 0.0 - the manifest COUNTS the missing records, the
                             co-move gate REPORTS how many it excluded, the expanded universe is EMPTY BY A
                             STATED GATE, and the derived status is NOT "current" while facts are missing.
  C. FACTS LAND              the same calls then produce real numbers - so A/B are testing absence, not a
                             broken rig.

Run: python cold_rig.py   (a few seconds; nothing outside its own machine is read or written except the
curated successions, read only; the S&P list's pages are a hand fetcher's).
"""

import os
import shutil
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))                       # app/ (refresh)
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "library"))   # the library it exercises
import datetime as dt                                   # noqa: E402
import json                                             # noqa: E402
from pathlib import Path                                # noqa: E402

import world                                            # noqa: E402
import factstore as fs                                  # noqa: E402
import ingest                                           # noqa: E402
import paths                                            # noqa: E402
import polygon_fetch as pf                              # noqa: E402
import rig_runs                                         # noqa: E402
import env  # noqa: E402,F401                        # where this process stands: where its starter named it, else a session's own (env.stand_as)

FAILS = []


def check(ok, what, note=""):
    print(f"  {'ok  ' if ok else 'FAIL'}  {what}" + (f"   [{note}]" if note else ""))
    if not ok:
        FAILS.append(what)


def _fresh_modules():
    """Drop the viz modules' dataset caches between phases (they memoize per dataset mtime; a rig that
    rebuilds the dataset twice in one process must not read the first build's memo)."""
    for m in ("dataset_query", "derivations", "strategy", "comove"):
        sys.modules.pop(m, None)


def main():
    home = rig_runs.hand_machine("app/cold_rig.py")              # the machine that has nothing: every store, the dataset and every derived cache live in it, whoever started this
    asked, was = [], pf.get_raw
    pf.get_raw = lambda url, *a, **k: (asked.append(url), was(url, *a, **k))[1]   # the one door every ask of the vendor goes through: the rig's fetcher answers in its place, and this says so
    import exchange_time as XT
    S = [d for d in XT.Calendar.xnys().dates if d >= "2020-01-02"][:45]  # the exchange's first 45 sessions of 2020: the world tree's correlation needs 40 returns (comove.CMV_MIN_OVERLAP)
    tgt = dt.date.fromisoformat(S[-1])
    now = dt.datetime(tgt.year, tgt.month, tgt.day, 23, 0, 0)
    ingest.START = S[0]                                          # the calendar's window is the fake world's: the exchange's first sessions of 2020
    ingest.latest_expected_session = lambda now_utc=None: tgt    # the fake world's clock: its last session is the last one closed
    fk = ingest._Fake(S)                                         # the vendor, for every step of this rig
    print(f"cold rig in {home}")

    # ---------------------------------------------------------------- A. nothing at all
    print("\nA. an empty machine")
    import sp500_universe as spu
    try:
        spu.universe()
        check(False, "a reader that arrives before the S&P list fails loudly")
    except RuntimeError as e:
        check("index_list.refresh" in str(e), "a reader that arrives before the S&P list fails loudly",
              "and names its writer")
    import index_list as ixl
    ixl.refresh(ixl.Hand({ixl.PAGES["members"]: (1, 1, ixl.members_page([("AAA", "A Co", "Energy", "1")])), ixl.PAGES["changes"]: (2, 1, ixl.changes_page([("January 3, 2020", "AAA", "A Co", "", "")]))}))   # what every pass does first (refresh._passes)
    check(spu.universe(), "the list's replies land and the universe reads")
    import dataset_query as dq
    try:
        ingest.sessions()
        check(False, "ingest.sessions() refuses an empty store")
    except ingest.StoreIncomplete:
        check(True, "ingest.sessions() refuses an empty store")
    try:
        world.build(fetch=fk)
        check(False, "the world refuses to build over an empty store")
    except ingest.StoreIncomplete:
        check(True, "the world refuses to build over an empty store")
    check(not world.facts_path().exists(), "no facts were written", "a refusal must leave nothing behind")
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
    rep = ingest.sync(root=paths.INGEST, fetch=fk, now=now, target=tgt)
    check(rep["missing"] == 0 and rep["present"] == len(S), "the fake store completed", f"{rep['present']} sessions")
    shutil.rmtree(paths.REF, ignore_errors=True)                 # the sync's facts step fetched them from the fake: take them away again - THIS is the cold-machine shape
    paths.REF.mkdir(parents=True, exist_ok=True)
    _fresh_modules()
    r = world.build(fetch=fk)                                    # the hand fetcher stands in for the vendor here too: the build asks it for the identities the store's names lack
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
    caps = dv.compute("marketcap", "full", 0.0, dq.SIZE, int(ds["matrix"]["starts"][max(0, N - 5)]), int(ds["matrix"]["ends"][N - 1]), ds=ds)["values"]
    zeros = [t for t, v in caps.items() if v == 0]
    check(caps and all(v is None for v in caps.values()),
          "MARKET CAP IS NULL WITHOUT A SHARE COUNT - never 0.0", f"{len(caps)} names, {len(zeros)} zeros")
    U = E.universe("full", 0.0)                                  # (the top-cap strategy's own checks went with it, 2026-10-02: no strategy left ranks by market cap; the null law is checked on the derivation above)
    wt = comove.world_tree(comove.Struct(U["kind"], U["floor"], dq.SIZE, N, int(ds["matrix"]["ends"][N - 1])))   # the structure as the product makes it (comove.Struct): the whole history at the kept size
    check(wt["N"] == sum(1 for s2 in U["stocks"] if s2.get("px")) and "root" in wt,
          "the world tree measures every PRICED name - share counts are not its gate (2026-09-04: the tree replaced the share-gated structure)", f"N={wt['N']}")
    exp = json.loads(dq.members("expanded", dq.FLOOR))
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
    ingest.sync(root=paths.INGEST, fetch=fk, now=now + dt.timedelta(seconds=ingest.UNPOSTED_COOLDOWN + 1), target=tgt)
    check(ingest.facts_status()["missing"] == 0, "the facts store completes")
    _fresh_modules()
    world.build(fetch=fk)
    import dataset_query as dq                                   # noqa: F811
    import derivations as dv                                     # noqa: F811
    import comove                                                # noqa: F811
    import strategy as E                                         # noqa: F811
    ds = dq._load()
    mx = ds["matrix"]
    caps = dv.compute("marketcap", "full", 0.0, dq.SIZE, int(mx["starts"][max(0, len(mx["starts"]) - 5)]), int(mx["ends"][-1]), ds=ds)["values"]
    live = {t: v for t, v in caps.items() if v}
    check(len(live) >= 4 and all(v > 0 for v in live.values()), "market cap is a real number once shares exist", f"{len(live)} priced")
    U = E.universe("full", 0.0)
    wt = comove.world_tree(comove.Struct(U["kind"], U["floor"], dq.SIZE, len(ds["dates"]), int(mx["ends"][len(ds["dates"]) - 1])))
    check(wt["N"] == sum(1 for s2 in U["stocks"] if s2.get("px")), "the world tree still measures every priced name once shares exist", f"N={wt['N']}")

    # ---------------------------------------------------------------- the store contract's terminal state
    print("\nD. the fact-store contract (a source that will never answer)")
    from paths import QUARTERS
    fs.write_absent(QUARTERS, "DEADCO", "edgar-404", {"q": []})
    check(fs.status(QUARTERS, ["DEADCO"])["missing"] == 0,
          "a stored ABSENCE counts as present, so a store whose rest can never be served COMPLETES")
    check(fs.is_absent(fs.read(QUARTERS, "DEADCO")) and fs.read(QUARTERS, "DEADCO")["fetched"],
          "...and it is stamped and recognisable, so a reader can say WHY the name is empty")

    check(not asked and fk.calls, "THE VENDOR WAS NEVER ASKED: every question went to the rig's own fetcher", f"{len(asked)} to the vendor {asked[:3]}, {len(fk.calls)} to the rig's own")
    print("\ncold rig:", "PASS" if not FAILS else f"FAIL ({len(FAILS)}): " + " | ".join(FAILS))
    return not FAILS


if __name__ == "__main__":
    sys.exit(0 if main() else 1)
