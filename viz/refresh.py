"""Refresh the market-explorer data — POLYGON only, no yahoo.

Prices/volume/reference live in researchv2/_polycache (downloaded once from Polygon);
researchv2/polygon_build.py assembles the survivorship-free data.js from them.
serve.py runs this before serving index.html.

Behavior:
  - if the cache is behind the latest US session, PULL the missing days from Polygon
    (incremental: SPY sets the calendar, grouped-daily fills the universe) and rebuild;
  - if Polygon can't be reached (offline / not posted yet), serve the cached data and
    mark the target so we don't retry it until a newer session appears;
  - if the builder changed OR the cache is newer than data.js (an out-of-band
    fetch, or a synced cache from the other machine), rebuild it (no network);
  - otherwise serve what's there. All open-time reads are local unless a NEW session
    is genuinely available.
"""

import datetime as _dt
import json as _json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
BUILDER = ROOT / "researchv2" / "polygon_build.py"
MARKER = HERE / ".last_refresh"
STATUS = HERE / ".data_status.json"            # last refresh outcome, surfaced to the browser (/datastatus)
RETRY_COOLDOWN = _dt.timedelta(minutes=2)      # after a just-closed session isn't posted YET, re-attempt after this -- not "once per day"
sys.path.insert(0, str(ROOT / "researchv2"))   # so `import polygon_build / polygon_fetch` works


def rebuild_datajs():
    import polygon_build
    polygon_build.main()


def datajs_stale():
    dj = HERE / "data.js"
    if not dj.exists():
        return True
    djm = dj.stat().st_mtime
    if BUILDER.stat().st_mtime > djm:            # builder code changed -> rebuild
        return True
    import polygon_fetch as pf                   # cache advanced out-of-band (a direct polygon_fetch run, or the other machine's synced cache)? SPY.json is the calendar anchor -- rewritten on every new session, so a newer SPY.json than data.js means the cache is ahead of the browser file.
    spy = pf.CACHE / "SPY.json"
    return spy.exists() and spy.stat().st_mtime > djm


def _load_marker():
    """(target_iso, last_attempt_dt). Tolerates the legacy bare-date marker (-> retry allowed)."""
    if not MARKER.exists():
        return None, None
    txt = MARKER.read_text().strip()
    if "|" in txt:
        t, ts = txt.split("|", 1)
        try:
            return t, _dt.datetime.fromisoformat(ts)
        except ValueError:
            return t, None
    return txt, None


def _save_marker(target, when):
    MARKER.write_text(f"{target.isoformat()}|{when.isoformat(timespec='seconds')}")


def _write_status(through, target, checked, state, note=""):
    """Surfaced to the browser (/datastatus) so the data's freshness is VISIBLE, not guessed."""
    try:
        STATUS.write_text(_json.dumps({"through": str(through), "target": target.isoformat(),
                                       "checked": checked.isoformat(timespec="seconds"),
                                       "state": state, "note": note}))
    except OSError:
        pass


def main():
    import polygon_fetch as pf
    target = pf.latest_expected_session()
    last = pf.cache_last_date()
    now = _dt.datetime.now()
    mtarget, mtime = _load_marker()
    # Skip the network pull ONLY when we just tried this exact target within the cooldown. The old
    # code wrote the target and never retried it that day, so a refresh AFTER Polygon finally posted
    # the session did nothing. Time-throttling means a refresh keeps retrying until the data lands.
    cooling = (mtarget == target.isoformat() and mtime is not None and now - mtime < RETRY_COOLDOWN)

    err = None
    if last is not None and last < target and not cooling:
        print(f"cache behind ({last} < {target}); pulling new sessions from Polygon...", flush=True)
        try:
            new_last = pf.update_to(target)
            if new_last is None or new_last < target:   # not posted yet -> record the TIME, retry after the cooldown
                _save_marker(target, now)
            rebuild_datajs()
            print(f"refreshed from Polygon (now through {new_last}); opening.")
        except Exception as e:
            err = str(e)[:200]
            _save_marker(target, now)                   # throttle hard errors too, but still retry after the cooldown
            print(f"Polygon refresh failed ({e}); serving cached data.", flush=True)
    elif datajs_stale():
        print("rebuilding data.js from the Polygon cache (no refetch)...", flush=True)
        rebuild_datajs()
    else:
        print("data ready (Polygon); opening.")

    through = pf.cache_last_date()
    if err is not None:
        _write_status(through, target, now, "error", err)
    elif through is not None and through >= target:
        _write_status(through, target, now, "current")
    else:
        _write_status(through, target, now, "waiting", f"{target} not posted by Polygon yet")


if __name__ == "__main__":
    main()
