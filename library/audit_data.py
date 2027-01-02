"""Data audit — the selftest of DATA. Runs after every rebuild; every past incident is a
permanent check here, the same way viz/selftest.js grew one check per shipped UI bug.

Philosophy (no oracle exists for market data, so): internal consistency, cross-field
agreement, physical invariants, temporal continuity — and when a value fails, it must be
ABSENT AND LOUD in the app, never silently wrong.

Audits THE ONE SOURCE: .local/derived/dataset.bin (through dataset_reader — the same decode the server's
engine runs on) plus the day store's completeness (ingest.store_status). The population the
per-bar checks walk is the S&P universe (PIT) + the watchlist extras — the names the app puts
in front of a human; the whole-market tail (penny stocks with 1:1000 reverse splits) is where
"jumps" are the norm and would drown the registry.

Incident registry -> check:
  BNY/META/GEN/WTW/CTRA/IR ticker-reuse splices (2026-07)   -> continuity
  half-synced 97-stock data.js (2026-07-21)                 -> collapse (now: the S&P slice of the dataset)
  frozen preliminary volumes, 26-47% undercount (2026-07)   -> freshness (settling is fixed in ingest; staleness shows here)
  BE filer XBRL scale error, EPS -100/379.63 (2026-07-21)   -> eps_plausible
  BKNG split-mixed ttm (pre/post-split quarters summed)     -> eps_splitmix
  GOOG vendor-lag EPS (same number two quarters)            -> fin_freshness
  a cold start: build read a missing session (2026-08-18) -> store (the day store is complete)

Exit code 1 on any FAIL. Writes paths.STATE / data_audit.json for /datastatus surfacing.

Run: python audit_data.py --run (the audit of the data this process stands on); --selftest (what its command line refuses).
"""

import json
import sys
from pathlib import Path

import fileio
import modes
import paths
import env  # noqa: E402,F401                        # where this process stands: where its starter named it, else a session's own (env.stand_as)

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
MODES = {"--run": {}, "--selftest": {}}                     # every word this program knows (modes.py)


def out():
    """THE AUDIT'S VERDICT in the instance's state, asked of paths.STATE when it is used (never bound at import): its one definition,
    written here and read by the refresh's status."""
    return paths.STATE / "data_audit.json"


# Adjudicated continuity events: every splice-signature jump the audit flags must be judged ONCE —
# either it is a split / exchange the source lacks (a CONFIRMED fact goes to library/data/corrections.json) or a REAL market event recorded
# here with its reason. A jump in neither registry FAILS the audit until a human adjudicates it.
CONTINUITY_KNOWN = {
    ("FRC", "2023-03-13"): "First Republic collapse -62% (real crash, SVB contagion)",
    # RVI's two entries were RE-ADJUDICATED 2026-08-05: the "2026-03-06 post-liquidation shell
    # repricing" judgment was WRONG — that jump was Robinhood Ventures Fund I's IPO on the reused
    # ticker (since 2026-09-22 the identity ledger keeps the two securities as two records, so neither jump can occur).
    # A misjudgment stays visible here rather than vanishing: the registry is the record of
    # judgments, including the corrected ones.
    ("LUNR", "2023-02-16"): "de-SPAC low-float squeeze +251% (real)",
    ("LUNR", "2023-02-23"): "squeeze unwind -75% (real)",
    ("TVRD", "2025-10-13"): "single-name crash -84% (presumed real from chart context; re-adjudicate if TVRD ever looks wrong)",
    ("MRNA", "2026-08-19"): "Moderna +177% on news (real: gapped open at 116.02 from a 62.96 close, volume 25-50x normal, the level held at 133-145 the next days)",
}


def run():
    """Returns (fails, warns, lines). Fast (~10s) — safe after every rebuild."""
    from paths import QUARTERS
    from sp500_universe import universe
    import dataset_reader as dr
    import ingest

    lines, fails, warns = [], 0, 0

    def rec(level, name, msg):
        nonlocal fails, warns
        if level == "FAIL":
            fails += 1
        elif level == "WARN":
            warns += 1
        lines.append((level, name, msg))
        print(f"  [{level}] {name}: {msg}")

    # -- store: the day store is complete against its calendar (the cold-start class: a build must never reach for a missing session)
    st = ingest.store_status()
    rec("FAIL" if st["missing"] or not st["expected"] else "OK", "store",
        f"{st['present']}/{st['expected']} sessions present" + (f", missing {st['missing'][:4]}" if st["missing"] else "") + (", NO CALENDAR" if not st["expected"] else ""))

    d = dr.load()
    dates, stocks, extras = d["dates"], d["stocks"], d.get("extras", [])
    N = len(dates)

    # -- structure: arrays aligned, calendar strictly increasing (a misalignment shifts every candle)
    bad = sum(1 for i in range(1, N) if dates[i] <= dates[i - 1])
    rec("FAIL" if bad else "OK", "structure.calendar", f"{N} dates, {bad} ordering violations")
    mis = [s["t"] for s in stocks + extras for arr in ("px", "o", "h", "l", "vol") if len(s.get(arr) or []) != N]
    rec("FAIL" if mis else "OK", "structure.arrays", f"{len(set(mis))} names misaligned" + (f": {sorted(set(mis))[:6]}" if mis else ""))

    # -- collapse: the dataset must carry (nearly) the whole S&P universe (the mid-sync incident: a build that lost a quarter of it)
    uni = len(universe())
    frac = len(stocks) / max(1, uni)
    rec("FAIL" if frac < 0.75 else "OK", "collapse", f"{len(stocks)}/{uni} universe names in the dataset's S&P slice ({frac:.0%})")

    # -- freshness: THE BUILD RULE'S OWN VERDICT (world.stale, the one the refresh's status and its pass read): stale is a WARN, since the next pass
    # rebuilds it; a session held by the store or shown from the feed whose candle the records have not yet reached is no gap (ingest.reaches_said)
    import world
    v = world.stale()
    rec("WARN" if v else "OK", "freshness", (f"the world is stale - {v[0]}: {v[1]}; " if v else "")
        + ingest.reaches_said(dates[-1], st))

    # -- ohlc coherence: l <= o,c <= h within rounding tolerance (0.5%)
    viol = names = 0
    for s in stocks + extras:
        px, o, h, l = s["px"], s["o"], s["h"], s["l"]
        n = 0
        for i in range(N):
            if px[i] is None or o[i] is None or h[i] is None or l[i] is None:
                continue
            tol = 0.005 * max(abs(h[i]), 1e-9)
            if l[i] > min(o[i], px[i]) + tol or max(o[i], px[i]) > h[i] + tol:
                n += 1
        if n:
            names += 1
            viol += n
    rec("FAIL" if viol > 50 else ("WARN" if viol else "OK"), "ohlc", f"{viol} bar(s) violate l<=o,c<=h across {names} name(s)")

    # -- continuity: overnight jumps that mean two ENTITIES under one symbol (the BNY class).
    #    Adjudicated real events (crashes, squeezes, liquidation payouts) pass via CONTINUITY_KNOWN;
    #    anything NEW fails until judged (a confirmed split / exchange -> corrections.json; real -> the registry); a reused ticker cannot reach here: one record is one security (identity.py).
    splices, known = [], 0
    for s in stocks + extras:
        px, prev = s["px"], None
        for i in range(N):
            v = px[i]
            if v is None:
                continue
            if prev is not None and prev > 0:
                r = v / prev
                if r > 2.5 or r < 0.4:
                    if (s["t"], dates[i]) in CONTINUITY_KNOWN:
                        known += 1
                    else:
                        splices.append(f"{s['t']}@{dates[i]} x{r:.1f}")
            prev = v
    rec("FAIL" if splices else "OK", "continuity",
        f"{len(splices)} UNADJUDICATED jump(s), {known} known real event(s)" + (f": {splices[:5]}" if splices else ""))

    # -- eps plausibility: filed eps must imply a sane share count (BE filer scale-error class)
    bad_eps = []
    fin_files = [f for f in QUARTERS.glob("*.json") if not f.name.startswith("_")]   # the folder's _checked.json is bookkeeping, not a record (2026-09-08)
    for f in fin_files:
        try:
            rows = fileio.read_json(f).get("q", [])
        except Exception:
            bad_eps.append(f"{f.stem}:unreadable")
            continue
        for x in rows:
            eps, ni = x.get("eps"), x.get("ni")
            if eps is None:
                continue
            if abs(eps) > 400 or (ni is not None and abs(eps) >= 0.02 and not (1e6 <= abs(ni / eps) <= 5e10)):
                bad_eps.append(f"{f.stem}@{x.get('end')}={eps}")
            elif ni is not None and abs(eps) >= 0.05 and abs(ni) >= 2e7 and (eps > 0) != (ni > 0):
                bad_eps.append(f"{f.stem}@{x.get('end')} SIGN eps={eps} vs ni={ni:,.0f}")   # YTD differencing across a SPLIT flips signs (NFLX -17.14 on +$2.4B)
    rec("FAIL" if bad_eps else "OK", "eps_plausible", f"{len(bad_eps)} implausible eps quarter(s) in {len(fin_files)} QUARTERS files" + (f": {bad_eps[:5]}" if bad_eps else ""))

    # -- eps split-mix: implied share count must be CONTINUOUS across a ttm window (BKNG class —
    #    summing pre- and post-split as-reported quarters fabricates the ttm)
    mixed = []
    for f in fin_files:
        try:
            rows = fileio.read_json(f).get("q", [])[:4]
        except Exception:
            continue
        imp = [abs(x["ni"] / x["eps"]) for x in rows
               if x.get("eps") is not None and x.get("ni") is not None and abs(x["eps"]) >= 0.02]
        if len(imp) >= 2 and max(imp) / min(imp) > 3:
            mixed.append(f"{f.stem} (implied shares x{max(imp) / min(imp):.0f})")
    rec("WARN" if mixed else "OK", "eps_splitmix", f"{len(mixed)} name(s) with a share-count break inside the ttm" + (f": {mixed[:5]}" if mixed else ""))

    # -- fin freshness: an eps shown in the app must come from a recent quarter (GOOG vendor-lag class)
    stale = []
    eps_names = {s["t"] for s in stocks + extras if s.get("eps") is not None}
    import datetime as dt
    today = dt.date.today()
    for f in fin_files:
        if f.stem not in eps_names:
            continue
        try:
            newest = max((x.get("end") or "" for x in fileio.read_json(f).get("q", [])), default="")
        except Exception:
            continue
        if newest and (today - dt.date.fromisoformat(newest)).days > 140:
            stale.append(f"{f.stem}({newest})")
    rec("WARN" if stale else "OK", "fin_freshness", f"{len(stale)} name(s) pricing P/E off a >140-day-old quarter" + (f": {stale[:5]}" if stale else ""))

    fp = dr.fingerprint()
    try:
        out().write_text(json.dumps({"fails": fails, "warns": warns, "dataset": {"fingerprint": fp[0], "built": fp[1], "through": dates[-1]},
                                   "checks": [{"level": lv, "name": nm, "msg": m} for lv, nm, m in lines]}))
    except OSError:
        pass
    return fails, warns, lines


def _selftest():
    """Its command line, asked for real on a machine of the rig's own (rig_runs.hand_machine): no audit of the machine's data can come of it."""
    import subprocess
    import rig_runs
    home = rig_runs.hand_machine("library/audit_data.py", "--selftest")
    ok = True
    for words in (["--help"], ["anything"], [], ["--run", "--selftest"]):
        r = subprocess.run([sys.executable, str(Path(__file__).resolve()), *words], capture_output=True, text=True, timeout=120)
        made = [p.relative_to(home).as_posix() for p in home.rglob("*") if p.is_file()]
        good = r.returncode == 2 and not r.stdout and "refused, nothing started" in r.stderr and "--run" in r.stderr.split("The words it knows:")[-1] and not made
        ok &= good
        print(("PASS " if good else "FAIL ") + "asked %s the audit refuses, says the words it knows, and reads and writes nothing" % (" ".join(words) or "nothing") + ("" if good else "  %s" % ((r.returncode, r.stdout[-300:], r.stderr[-300:], made),)))
    print("RESULT:", "ALL PASS" if ok else "FAIL")
    return ok


def main():
    if modes.asked(sys.argv[1:], MODES, "library/audit_data.py")[0] == "--selftest":
        sys.exit(0 if _selftest() else 1)
    print("data audit:")
    fails, warns, _ = run()
    print(f"audit: {fails} FAIL, {warns} WARN")
    sys.exit(1 if fails else 0)


if __name__ == "__main__":
    main()
