"""Refresh the market-explorer data — POLYGON only, no yahoo.

Raw prices live in the per-machine .local cache (per-ticker daily aggs + the whole-market grouped
day files); researchv2/build_dataset.py assembles THE dataset the server slices (viz/dataset.bin +
manifest) from them. serve.py runs this before serving index.html and every 5 minutes.

Behavior:
  - if the cache is behind the latest US session, PULL the missing days from Polygon
    (incremental: SPY sets the calendar, grouped-daily fills the universe — and each grouped
    response is SAVED to the grouped cache, so the whole market advances, not just the S&P);
  - if Polygon can't be reached (offline / not posted yet), serve the cached data and
    mark the target so we don't retry it until a newer session appears;
  - if the dataset is older than the cache or than its builder (an out-of-band fetch, a
    backfill run, a code change), rebuild it (no network);
  - otherwise serve what's there. All open-time reads are local unless a NEW session
    is genuinely available.

The dataset rebuild covers ~24k names and takes minutes, so it runs on a BACKGROUND thread: the
page load that noticed new sessions is never blocked on it, the builder commits atomically and
the server hot-reloads on the blob's mtime, so the browser's next query simply sees the new
sessions. Until it lands the status says so ("building"): the freshness chip reports what the
BROWSER can actually read (the dataset's last session), never the cache's — a "current" that
the chart can't show yet is the false-pass this file exists to prevent.

data.js (the retired browser dump) is still rebuilt alongside, because audit_data and the
research scripts read it — they move onto dataset.bin next; then that rebuild goes.
"""

import datetime as _dt
import json as _json
import sys
import threading
import time as _time
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
BUILDER = ROOT / "researchv2" / "polygon_build.py"
DS_BUILDER = ROOT / "researchv2" / "build_dataset.py"
DS_BIN = HERE / "dataset.bin"
MARKER = HERE / ".last_refresh"
STATUS = HERE / ".data_status.json"            # last refresh outcome, surfaced to the browser (/datastatus)
RETRY_COOLDOWN = _dt.timedelta(minutes=2)      # after a just-closed session isn't posted YET, re-attempt after this -- not "once per day"
RESETTLE_MARKER = HERE / ".last_resettle"      # throttle for the recent-tail re-settle (main() runs on every F5)
RESETTLE_COOLDOWN = _dt.timedelta(hours=1)     # late off-exchange volume finalizes within ~1-2 days; an hourly re-check catches it without re-hitting Polygon every page load
RESETTLE_WINDOW = 7                            # sessions of tail to re-pull & overwrite (settles within ~1-2; 7 is safe margin)
sys.path.insert(0, str(ROOT / "researchv2"))   # so `import polygon_build / polygon_fetch` works


def rebuild_datajs():
    import polygon_build
    polygon_build.main()
    try:                                           # data audit after EVERY rebuild — the selftest of data: every past
        import audit_data                          # incident (splices, collapse, BE eps, split-mix, vendor lag) is a
        fails, warns, _ = audit_data.run()         # permanent check; verdict lands in .data_audit.json for /datastatus
        print(f"data audit: {fails} FAIL, {warns} WARN")
    except Exception as e:
        print(f"data audit skipped ({str(e)[:120]})", flush=True)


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


# --- the dataset (viz/dataset.bin): what the browser actually reads ---
_ds_build = {"lock": threading.Lock(), "running": False, "started": None, "error": None}


def dataset_through():
    """Last session IN THE DATASET — the honest 'through' for the browser (its whole calendar is the
    manifest's dates). Read via dataset_query's mtime-keyed loader: free inside the server process."""
    try:
        import dataset_query as dq
        return dq._load()["dates"][-1]
    except Exception:
        return None


def dataset_stale():
    """The dataset must be rebuilt when: it doesn't exist; its builder changed; the raw cache moved
    past it (SPY.json = the calendar anchor, rewritten on every new session; the newest grouped day
    file = the whole market's edge, advanced by the daily fetch, the settle re-pull or a backfill)."""
    if not DS_BIN.exists():
        return True
    bm = DS_BIN.stat().st_mtime
    if DS_BUILDER.stat().st_mtime > bm:
        return True
    import polygon_fetch as pf
    spy = pf.CACHE / "SPY.json"
    if spy.exists() and spy.stat().st_mtime > bm:
        return True
    from paths import GROUPED
    newest = max((p.stat().st_mtime for p in GROUPED.glob("*.json")), default=0)
    return newest > bm


def rebuild_dataset_async():
    """Rebuild dataset.bin on a background thread — one build at a time (a second request while one
    runs is a no-op; the next refresh pass re-evaluates staleness against the finished build)."""
    with _ds_build["lock"]:
        if _ds_build["running"]:
            return False
        _ds_build.update(running=True, started=_dt.datetime.now(), error=None)

    def _run():
        t0 = _time.time()
        try:
            import build_dataset
            build_dataset.main()
            print(f"dataset rebuilt in {_time.time() - t0:.0f}s (through {dataset_through()})", flush=True)
        except Exception as e:
            _ds_build["error"] = str(e)[:200]
            print(f"dataset rebuild FAILED: {e}", flush=True)
        finally:
            with _ds_build["lock"]:
                _ds_build["running"] = False

    threading.Thread(target=_run, name="dataset-rebuild", daemon=True).start()
    return True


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


def _write_status(through, target, checked, state, note="", cache_through=None):
    """Surfaced to the browser (/datastatus) so the data's freshness is VISIBLE, not guessed.
    `through` = the DATASET's last session (what the browser can read); `cache_through` = the raw
    cache's, which runs ahead while a rebuild is pending/running (state 'building')."""
    try:
        STATUS.write_text(_json.dumps({"through": str(through), "target": target.isoformat(),
                                       "checked": checked.isoformat(timespec="seconds"),
                                       "state": state, "note": note,
                                       "cache_through": str(cache_through) if cache_through is not None else None,
                                       "building": bool(_ds_build["running"])}))
    except OSError:
        pass


def _resettle_due(now):
    if not RESETTLE_MARKER.exists():
        return True
    try:
        return now - _dt.datetime.fromisoformat(RESETTLE_MARKER.read_text().strip()) >= RESETTLE_COOLDOWN
    except ValueError:
        return True


def _save_resettle(now):
    try:
        RESETTLE_MARKER.write_text(now.isoformat(timespec="seconds"))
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

    # Re-settle the recent tail: late off-exchange volume finalizes AFTER the close, so a freshly
    # captured daily bar is a preliminary undercount until re-pulled (see resettle_recent). Throttled
    # so an F5-heavy session doesn't re-hit grouped-daily every load; rebuilds only if a bar changed.
    if err is None and _resettle_due(now):
        try:
            n = pf.resettle_recent(RESETTLE_WINDOW)
            _save_resettle(now)
            if n:
                print(f"re-settled {n} recent daily bars (late off-exchange volume); rebuilding.", flush=True)
                rebuild_datajs()
        except Exception as e:
            print(f"re-settle skipped ({str(e)[:120]})", flush=True)

    # THE dataset the browser reads: rebuild (in the background) whenever the raw cache or the builder
    # moved past it — new sessions, re-settled bars, a backfill, a code change. Staleness is judged by
    # mtimes so an out-of-band change is caught the same way as one made here.
    if dataset_stale() and rebuild_dataset_async():
        print("dataset.bin is behind the cache; rebuilding in the background (the chart shows the new sessions when it lands).", flush=True)

    cache_through = pf.cache_last_date()
    through = dataset_through()                     # what the browser can actually read
    building = _ds_build["running"]
    if err is not None:
        _write_status(through, target, now, "error", err, cache_through)
    elif _ds_build["error"]:
        _write_status(through, target, now, "error", "dataset rebuild failed: " + _ds_build["error"], cache_through)
    elif through is not None and str(through) >= target.isoformat():
        _write_status(through, target, now, "current", "", cache_through)
    elif building or (cache_through is not None and through is not None and str(cache_through) > str(through)):
        _write_status(through, target, now, "building", f"dataset rebuilding to {cache_through}", cache_through)
    else:
        _write_status(through, target, now, "waiting", f"{target} not posted by Polygon yet", cache_through)


if __name__ == "__main__":
    main()
