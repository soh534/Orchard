"""Refresh the market-explorer data — POLYGON only, no yahoo.

Prices/volume/reference live in researchv2/_polycache (downloaded once from Polygon);
researchv2/polygon_build.py assembles the survivorship-free data.js from them.
serve.py runs this before serving index.html.

Behavior:
  - if the cache is behind the latest US session, PULL the missing days from Polygon
    (incremental: SPY sets the calendar, grouped-daily fills the universe) and rebuild;
  - if Polygon can't be reached (offline / not posted yet), serve the cached data and
    mark the target so we don't retry it until a newer session appears;
  - if only the builder changed, rebuild data.js from the cache (no network);
  - otherwise serve what's there. All open-time reads are local unless a NEW session
    is genuinely available.
"""

import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
BUILDER = ROOT / "researchv2" / "polygon_build.py"
MARKER = HERE / ".last_refresh"
sys.path.insert(0, str(ROOT / "researchv2"))   # so `import polygon_build / polygon_fetch` works


def rebuild_datajs():
    import polygon_build
    polygon_build.main()


def datajs_stale():
    dj = HERE / "data.js"
    return (not dj.exists()) or (BUILDER.stat().st_mtime > dj.stat().st_mtime)


def main():
    import polygon_fetch as pf
    target = pf.latest_expected_session()
    last = pf.cache_last_date()
    marker = MARKER.read_text().strip() if MARKER.exists() else ""

    if last is not None and last < target and marker != target.isoformat():
        print(f"cache behind ({last} < {target}); pulling new sessions from Polygon...", flush=True)
        try:
            new_last = pf.update_to(target)
            if new_last is None or new_last < target:   # holiday / not posted yet -> don't retry same target
                MARKER.write_text(target.isoformat())
            rebuild_datajs()
            print(f"refreshed from Polygon (now through {new_last}); opening.")
            return
        except Exception as e:
            print(f"Polygon refresh failed ({e}); serving cached data.", flush=True)

    if datajs_stale():
        print("rebuilding data.js from the Polygon cache (no refetch)...", flush=True)
        rebuild_datajs()
    else:
        print("data ready (Polygon); opening.")


if __name__ == "__main__":
    main()
