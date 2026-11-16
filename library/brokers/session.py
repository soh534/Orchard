# -*- coding: utf-8 -*-
"""THE BROKER SESSION FACT (2026-09-29): one file, one writer, every reader.

The session between this machine and IBKR's account (through the Client Portal Gateway) has ONE owner - `app/gateway.py --own`,
the supervisor's gateway child - and this file is how everyone else knows its state: `.local/state/session.json`, written by the
owner on every check (every 30 s) and on every transition. The trader, the app server and the supervisor's page READ it; none of
them logs in, tickles, probes the port or re-initialises anything. Before this, seven ibind clients in two processes each kept
the session alive on their own, three pollers asked the gateway's status, and two paths logged in - so one drop became a storm
(1,660 logins to the paper account in four days, 2,210 unauthorised runs in one day).

  generation   counts the brokerage sessions this machine has had: +1 each time the session becomes authenticated after it was
               not (a login, a re-initialisation, or IBKR's own doing). An adapter whose client was built under an older generation
               rebuilds it (the suppressed questions and the accounts call belong to a session).
  ready        up, authenticated, and the fact younger than STALE_S - an owner that stopped writing is not believed.

  python library/brokers/session.py     the rig: the readiness rule on constructed facts
"""
import json
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import fileio
import paths
import env  # noqa: E402,F401                        # where this process stands: where its starter named it, else a session's own (env.stand_as)

FILE = paths.STATE / "state" / "session.json"
STALE_S = 150.0                                          # the owner writes every 30 s; five silent checks = not believed


def read(path=None):
    """The fact as the owner last wrote it, with its age in seconds; None when there is none or it cannot be read."""
    p = Path(path) if path else FILE
    try:
        f = fileio.read_json(p)
    except Exception:
        return None
    if not isinstance(f, dict):
        return None
    f["age_s"] = round(time.time() - float(f.get("epoch") or 0))
    return f


def write(f, path=None):
    """The owner's write: atomic, the epoch stamped here."""
    p = Path(path) if path else FILE
    p.parent.mkdir(parents=True, exist_ok=True)
    f = dict(f)
    f["epoch"] = time.time()
    f["at"] = time.strftime("%Y-%m-%d %H:%M:%S")
    fileio.write_json(p, f)
    return f


def fresh(f):
    """The owner said so recently: the fact's age is known and under STALE_S (an age of 0 - written this second - is the freshest of all;
    `or` would have made it missing, and did: the trader called an authenticated session not ready at 04:50:56 on 2026-09-29)."""
    if not f or f.get("age_s") is None:
        return False
    return float(f["age_s"]) < STALE_S


def ready(f):
    """The session can be used right now: the gateway answers, the session is authenticated, and the owner said so recently."""
    return bool(f) and bool(f.get("up")) and bool(f.get("authenticated")) and fresh(f)


def phrase(f, now=None):
    """The fact in words - for a log line, the pane, the page (now: the rig's clock; the wall clock otherwise)."""
    now = now if now is not None else time.time()
    if not f:
        return "no session fact yet (the owner has not written one)"
    age = f.get("age_s")
    if age is not None and age >= STALE_S:
        return "the owner has been silent for %ds (last said: %s)" % (age, f.get("phase") or "?")
    ph = f.get("phase") or "?"
    since = f.get("since") or "?"
    gen = f.get("generation")
    if ph == "authenticated":
        return "authenticated since %s (session %s, %d login%s)" % (since, gen, f.get("logins") or 0, "" if (f.get("logins") or 0) == 1 else "s")
    if ph == "lost":
        nxt = f.get("next_login_epoch") or 0
        wait = max(0, int(nxt - now))
        why = f.get("why") or ""
        return "lost since %s%s%s" % (since, (" - " + why) if why else "", (" - next login in %ds" % wait) if wait else "")
    if ph == "logging in":
        return "logging in since %s" % since
    if ph == "reinit":
        return "re-initialising the brokerage session since %s" % since
    if ph in ("down", "starting", "replacing"):
        return "%s since %s%s" % ({"down": "gateway not answering", "starting": "gateway starting", "replacing": "gateway being replaced"}[ph], since, (" - " + f["why"]) if f.get("why") else "")
    return "%s since %s" % (ph, since)


def summary(f):
    """What a page shows: the keys the pane and the status page read, plus the words."""
    if not f:
        return {"up": False, "authenticated": False, "phase": None, "generation": None, "word": phrase(f)}
    return {"up": bool(f.get("up")) and fresh(f), "authenticated": ready(f), "phase": f.get("phase"), "generation": f.get("generation"),
            "since": f.get("since"), "logins": f.get("logins"), "login": f.get("login"), "java_pid": f.get("java_pid"), "age_s": f.get("age_s"), "word": phrase(f)}


def _selftest():
    ok = True

    def chk(nm, cond, note=""):
        nonlocal ok
        ok = ok and bool(cond)
        print(("PASS " if cond else "FAIL "), nm, note)
    now = time.time()
    good = {"up": True, "authenticated": True, "connected": True, "phase": "authenticated", "generation": 3, "since": "2026-09-29 04:00:00", "logins": 1, "epoch": now}
    good["age_s"] = 5
    chk("up + authenticated + fresh = ready", ready(good))
    chk("a fact written this second (age 0) is the freshest of all: ready, up", ready(dict(good, age_s=0)) and summary(dict(good, age_s=0))["up"] and fresh(dict(good, age_s=0)))
    chk("a fact without an age is not fresh", not fresh(dict(good, age_s=None)) and not ready({k: v for k, v in good.items() if k != "age_s"}))
    chk("a stale fact is not ready, and says the owner is silent", not ready(dict(good, age_s=STALE_S + 1)) and "silent" in phrase(dict(good, age_s=STALE_S + 1)))
    chk("authenticated False = not ready", not ready(dict(good, authenticated=False)))
    chk("no fact = not ready, said", not ready(None) and "no session fact" in phrase(None))
    lost = dict(good, authenticated=False, phase="lost", next_login_epoch=now + 90, why="session ended")
    chk("a lost session says when the next login comes", "next login in" in phrase(lost) and "session ended" in phrase(lost), phrase(lost))
    chk("the summary carries the pane's keys and the words", summary(good)["up"] and summary(good)["authenticated"] and summary(good)["generation"] == 3 and "authenticated since" in summary(good)["word"])
    chk("the summary of a stale fact is down", not summary(dict(good, age_s=999))["up"])
    import tempfile
    p = Path(tempfile.mkdtemp(prefix="orchard-session-")) / "s.json"
    w = write({"up": True, "authenticated": True, "phase": "authenticated", "generation": 1}, p)
    r = read(p)
    chk("write then read: the epoch is stamped, the age is small, the fields survive", r and r["generation"] == 1 and r["age_s"] <= 1 and w["epoch"] == r["epoch"] and not p.with_suffix(".json.tmp").exists())
    print("RESULT:", "ALL PASS" if ok else "FAILURES")
    return ok


if __name__ == "__main__":
    sys.exit(0 if _selftest() else 1)
