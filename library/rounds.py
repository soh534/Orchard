"""A LOOP'S ROUND IS SAID. What it is in the world: a child of the supervisor that loops and catches its own errors, so that one failing
round does not end it, ends each round failing (with its error) or passing. That outcome is a fact of the loop, born at the round's end; a
loop that only prints it has failed unseen (the trader failed every round for days, the maker hundreds, each a line in its own log). Each
loop says its round here, under its own name; the supervisor reads every word kept (failing) and a failing one is its alert '<name>
failing' at once, standing until a round of that loop passes. One rule for every loop: a new loop says its rounds and is covered, the
supervisor names none of them.

  said(name, error=None)     the end of a round: its error (failing), or None (passing); written when the word changes
  failing()                  {name: the sentence} for every loop whose last round failed
  trader_marker()            the trader's round marker with its age and whether it is silent (ROUND_SECS, its wait between rounds)

The word is kept at STATE/rounds/<name>.json (the instance's own state: a rig's or a proving instance's loops say theirs apart).

Run: python rounds.py (rigs)."""
import time
from pathlib import Path

import env  # noqa: E402,F401                        # where this process stands: where its starter named it, else a session's own (env.stand_as)
import fileio
import paths

_KNOWN = {}                                          # (folder, name) -> the word as this process last wrote or read it: a word unchanged is not written again


def _home(state=None):
    return Path(state or paths.STATE) / "rounds"


def said(name, error=None, state=None):
    """The end of one round of loop `name`: `error` (its words) when it failed, None when it passed. The word is written when it changes -
    a loop failing the same way each round writes once, its first moment kept (since)."""
    p = _home(state) / ("%s.json" % name)
    key = (str(p.parent), name)
    if key not in _KNOWN:
        try:
            _KNOWN[key] = fileio.read_json(p)
        except FileNotFoundError:
            _KNOWN[key] = None
    was = _KNOWN[key]
    if error is None:
        word = {"failing": None, "passed_at": time.strftime("%Y-%m-%d %H:%M:%S")}
        if was is not None and was.get("failing") is None:
            return was
    else:
        error = str(error)[:600]
        if was is not None and was.get("failing") == error:
            return was
        word = {"failing": error, "since": was["since"] if (was is not None and was.get("failing") is not None) else time.strftime("%Y-%m-%d %H:%M:%S")}
    p.parent.mkdir(parents=True, exist_ok=True)
    fileio.write_json(p, word)
    _KNOWN[key] = word
    return word


def failing(state=None):
    """{name: the sentence} for every loop whose last round failed. ABSENT AND UNREADABLE ARE TWO FACTS: a loop with no word has said
    nothing; a word that cannot be read is said as such."""
    out = {}
    home = _home(state)
    if not home.exists():
        return out
    for p in sorted(home.glob("*.json")):
        try:
            d = fileio.read_json(p)
        except Exception as ex:
            out[p.stem] = "its round's word could not be read: %s: %s" % (type(ex).__name__, str(ex)[:300])
            continue
        if d.get("failing") is not None:
            out[p.stem] = "every round since %s has failed (the loop goes on, the next round tries again); the last: %s" % (d.get("since"), d["failing"])
    return out


def held(state=None):
    """The words as they lie on disk under a state: {file name: its bytes}, or None when that state has no rounds folder (absent is a fact
    too). A rig takes it of the state it was started on, at its first line and at its end: equal is the proof it said no round there."""
    home = _home(state)
    if not home.exists():
        return None
    return {p.name: p.read_bytes() for p in sorted(home.iterdir())}


ROUND_SECS = 120                                     # THE TRADER'S WAIT BETWEEN ROUNDS: trader.between_rounds waits it (a command ends it early); its marker is judged by it here
SILENT_ROUNDS = 3                                    # a marker older than this many rounds' waits: the trader is silent (2026-09-29) - the supervisor's alert and the Books pane's words


def trader_marker(state=None):
    """THE TRADER'S ROUND MARKER, READ (2026-09-29; one reader for the supervisor and the Books pane since 2026-12-12): what the trader's loop
    last said of itself (paths.round_file, written by trader.mark_round at a round's start, its progress and its end) with its age in
    seconds and whether it is silent (older than SILENT_ROUNDS waits); None when there is none or it cannot be read."""
    try:
        d = fileio.read_json(paths.round_file(state))
    except Exception:
        return None
    d["age_s"] = round(time.time() - float(d.get("epoch") or 0))
    d["stale"] = d["age_s"] > ROUND_SECS * SILENT_ROUNDS
    return d


def _selftest():
    import tempfile
    ok = True

    def chk(name, cond, note=""):
        nonlocal ok
        ok &= bool(cond)
        print(("PASS " if cond else "FAIL ") + name + ("" if cond else " - %r" % (note,)))
    st = Path(tempfile.mkdtemp(prefix="orchard-rounds-"))
    chk("no loop has said a round: nothing is failing", failing(st) == {})
    said("loopa", None, st)
    chk("a passing round is no alert", failing(st) == {})
    said("loopa", "AttributeError: boom", st)
    f1 = failing(st)
    chk("a failing round is said at once, in its words", list(f1) == ["loopa"] and "AttributeError: boom" in f1["loopa"], f1)
    m1 = (st / "rounds" / "loopa.json").stat().st_mtime_ns
    time.sleep(0.02)
    said("loopa", "AttributeError: boom", st)
    chk("the same failure next round is not written again, its first moment kept", (st / "rounds" / "loopa.json").stat().st_mtime_ns == m1)
    _KNOWN.clear()
    said("loopa", "AttributeError: boom", st)
    chk("...nor by a fresh process (the word read back, not remembered)", (st / "rounds" / "loopa.json").stat().st_mtime_ns == m1)
    said("loopb", "ValueError: other", st)
    chk("each loop is its own word", sorted(failing(st)) == ["loopa", "loopb"])
    said("loopa", None, st)
    chk("a round that passes clears that loop's alone", list(failing(st)) == ["loopb"], failing(st))
    (st / "rounds" / "loopc.json").write_text("{bent", encoding="utf-8")
    chk("a word that cannot be read is said so", "could not be read" in failing(st).get("loopc", ""), failing(st))
    st2 = Path(tempfile.mkdtemp(prefix="orchard-rounds-"))
    before = held(st2)
    said("loopd", None, st2)
    after = held(st2)
    said("loopd", "OSError: x", st2)
    chk("held: a state with no rounds folder is None, a word said is its bytes, a changed word is a changed hold",
        before is None and after is not None and list(after) == ["loopd.json"] and held(st2) != after, (before, after))
    st3 = Path(tempfile.mkdtemp(prefix="orchard-rounds-"))
    none_ = trader_marker(st3)
    (st3 / "state").mkdir()
    paths.round_file(st3).write_text('{"at": "2026-12-12 02:24:10", "epoch": %f, "phase": "fills"}' % (time.time() - 30), encoding="utf-8")
    young = trader_marker(st3)
    paths.round_file(st3).write_text('{"at": "2026-12-12 02:00:00", "epoch": %f, "phase": "cycle"}' % (time.time() - ROUND_SECS * SILENT_ROUNDS - 5), encoding="utf-8")
    old = trader_marker(st3)
    chk("THE TRADER'S ROUND MARKER: none written is None; 30 s old is not silent, its moment as written; older than %d rounds' waits is silent" % SILENT_ROUNDS,
        none_ is None and young["at"] == "2026-12-12 02:24:10" and 25 <= young["age_s"] <= 40 and not young["stale"] and old["stale"], (none_, young, old))
    print("RESULT:", "ALL PASS" if ok else "FAILURES")
    return ok


if __name__ == "__main__":
    import sys
    sys.exit(0 if _selftest() else 1)
