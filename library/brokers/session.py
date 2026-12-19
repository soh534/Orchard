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
  owner        the owner that writes it, as procs.said (pid@moment): another owner is one that RUNS AS ITSELF (other_owner) - a pid
               another process holds now names no one, and a bare pid (the record before 2026-12-15) is heard as no one.
  gateway      the process listening on the gateway's port at the last check, said - an observation for a person, never read back
               for a decision (the owner derives the gateway from the port at every check).
  launcher     the Java the owner started last (gateway.java_command), said: the next owner waits on it and ends its tree when it
               never bound the port.
  only_here    can another computer reach the signed-in gateway - its two layers, each its own fact. The gateway's: what the owner SAW once
               its gateway answered (gateway.answers_only_here): asked through this machine's other addresses, the gateway refused them
               ({"seen": true}), or not ({"seen": false}), or the machine has no other address ({"seen": null}); null until this owner has
               seen its gateway. The machine's, while the gateway's says NOT: "machine" {"kept_out": true | false | null, "words", "secs",
               "read"} - whether this computer's firewall keeps other computers out at the gateway's port (library/let_in.py), read again
               every gateway.MACHINE_EVERY_S. others(only_here) is the one reading of the two: the supervisor's alert and its page's line.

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
import procs
import env  # noqa: E402,F401                        # where this process stands: where its starter named it, else a session's own (env.stand_as)

FILE = paths.STATE / "state" / "session.json"
STALE_S = 150.0                                          # the owner writes every 30 s; five silent checks = not believed
FIELDS = frozenset((                                     # THE FACT'S FIELDS, named once: the owner keeps these of a record it reads, and write() refuses any other
    "owner", "gateway", "gateway_alive", "launcher", "java_started_epoch",
    "phase", "since", "since_epoch", "why", "up", "authenticated", "connected", "competing", "checked",
    "generation", "logins", "login", "login_epoch", "next_login_epoch", "fails", "misses", "drops",
    "tickle_epoch", "lost_epoch", "reinit_epoch", "only_here", "epoch", "at"))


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
    stray = sorted(set(f) - FIELDS)
    if stray:
        raise ValueError("the session fact holds no field %s" % ", ".join(stray))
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
    if ph in ("down", "starting"):
        return "%s since %s%s" % ({"down": "gateway not answering", "starting": "gateway starting"}[ph], since, (" - " + f["why"]) if f.get("why") else "")
    return "%s since %s" % (ph, since)


def summary(f):
    """What a page shows: the keys the pane and the status page read, plus the words."""
    if not f:
        return {"up": False, "authenticated": False, "phase": None, "generation": None, "others": others(None), "word": phrase(f)}
    return {"up": bool(f.get("up")) and fresh(f), "authenticated": ready(f), "phase": f.get("phase"), "generation": f.get("generation"),
            "since": f.get("since"), "logins": f.get("logins"), "login": f.get("login"), "owner": f.get("owner"), "gateway": f.get("gateway"),
            "only_here": f.get("only_here"), "others": others(f.get("only_here"), fresh(f)), "age_s": f.get("age_s"), "word": phrase(f)}


def others(oh, speaking=True):
    """CAN ANOTHER COMPUTER REACH THE SIGNED-IN GATEWAY - the one reading of only_here's two layers -> {"kept_out": True | False | None,
    "words"}. Kept out when EITHER layer keeps others out: the gateway refuses them (seen), or - the gateway's layer NOT - this computer's
    firewall is derived to keep them out (the machine's layer, kept_out True). False when neither is derived (the machine's layer let in, or
    not known): the alert. None - not known YET, no alert - when not seen yet, or the gateway's NOT while the machine's layer is not read
    yet: its first read is under way, and the owner says not known once it runs past let_in.ENDS_WITHIN_S (gateway.Owner._see_machine), so
    this stands only while the owner speaks (speaking: session.fresh of the fact) - a silent owner's read is not known."""
    if not oh:
        return {"kept_out": None, "words": "not seen yet"}
    if oh.get("seen") is True:
        return {"kept_out": True, "words": "the gateway refuses other computers (%s)" % oh.get("words")}
    if oh.get("seen") is None:
        return {"kept_out": True, "words": oh.get("words")}
    gw = "the gateway does not refuse other computers (%s)" % str(oh.get("words") or "").replace("NOT - ", "", 1)
    m = oh.get("machine")
    if not m and speaking:
        return {"kept_out": None, "words": gw + "; whether this computer's firewall keeps them out is being read (its first read, under way)"}
    if not m:
        return {"kept_out": False, "words": gw + "; whether this computer's firewall keeps them out is not known: the owner went silent before its read ended"}
    if m.get("kept_out") is True:
        return {"kept_out": True, "words": "%s; they are kept out by this computer's firewall - %s (read %s)" % (gw, m.get("words"), m.get("read"))}
    return {"kept_out": False, "words": "%s; NOT kept out by this computer's firewall - %s (read %s)" % (gw, m.get("words"), m.get("read"))}


def other_owner(f):
    """THE OWNER THE FACT NAMES, while it runs as itself and is not this process -> its Proc; None otherwise. The one definition of
    "another owner is alive": the owner's start refuses on it and the supervisor does not start its gateway child on it."""
    p = procs.heard((f or {}).get("owner"))
    if p is None or p == procs.me() or not procs.running(p):
        return None
    return p


def owner_words(p):
    """Another owner, for a person: what it is and what resumes ours."""
    return "another gateway owner is running (%s, started %s, %s) - ours starts when it ends; close it" % (
        procs.said(p), time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(procs.born_at(p))), procs.command(p) or "its command line not readable")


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
    nt = {"seen": False, "words": "NOT - asked through this computer's other addresses, the gateway did not refuse: the websocket from 192.0.2.6: answered 101"}
    o_none, o_seen, o_lo = others(None), others({"seen": True, "words": "seen: refused"}), others({"seen": None, "words": "not asked: no address but loopback"})
    o_unread = others(nt)
    o_kept = others(dict(nt, machine={"kept_out": True, "words": "on Public networks the rule 'Orchard: this computer only' blocks the port", "read": "t"}))
    o_let = others(dict(nt, machine={"kept_out": False, "words": "on Public networks the rule 'Java' lets this program in", "read": "t"}))
    o_unknown = others(dict(nt, machine={"kept_out": None, "words": "this computer's firewall could not be read", "read": "t"}))
    chk("OTHERS KEPT OUT, ONE READING OF TWO LAYERS: not seen - None; the gateway refuses, or nothing else can reach it - kept out; the gateway's NOT with the "
        "machine's layer kept out - kept out, saying which layer; let in or not known - NOT, each in its words; not read yet - not known yet (None), no alert",
        o_none["kept_out"] is None and o_seen["kept_out"] is True and o_lo["kept_out"] is True and o_kept["kept_out"] is True and "kept out by this computer's firewall" in o_kept["words"]
        and "'Orchard: this computer only'" in o_kept["words"] and "websocket" in o_kept["words"] and o_let["kept_out"] is False and "NOT kept out" in o_let["words"] and "'Java'" in o_let["words"]
        and o_unknown["kept_out"] is False and "could not be read" in o_unknown["words"] and o_unread["kept_out"] is None and "being read" in o_unread["words"],
        (o_none, o_seen, o_lo, o_unread, o_kept, o_let, o_unknown))
    o_silent = summary(dict(good, only_here=nt, age_s=STALE_S + 1))["others"]
    chk("...NOT READ YET STANDS ONLY WHILE THE OWNER SPEAKS: the owner's fact gone silent with its read under way - NOT, not known, in its words",
        o_silent["kept_out"] is False and "went silent" in o_silent["words"] and summary(dict(good, only_here=nt, age_s=0))["others"]["kept_out"] is None, o_silent)
    chk("...the summary carries it", summary(dict(good, only_here=dict(nt, machine={"kept_out": True, "words": "x", "read": "t"})))["others"]["kept_out"] is True and summary(good)["others"]["kept_out"] is None)
    import scratch
    p = Path(scratch.folder(prefix="orchard-session-")) / "s.json"
    w = write({"up": True, "authenticated": True, "phase": "authenticated", "generation": 1}, p)
    r = read(p)
    chk("write then read: the epoch is stamped, the age is small, the fields survive", r and r["generation"] == 1 and r["age_s"] <= 1 and w["epoch"] == r["epoch"] and not p.with_suffix(".json.tmp").exists())
    try:
        write({"phase": "authenticated", "java_pid": 26232}, p); refused = None
    except ValueError as ex:
        refused = str(ex)
    chk("a field the fact does not hold is refused at the write, named (the old bare 'java_pid')", refused is not None and "java_pid" in refused and read(p)["generation"] == 1, refused)
    chk("the summary names the owner and the gateway as said, and no bare pid", summary(dict(good, owner="1@2", gateway="3@4"))["owner"] == "1@2" and summary(dict(good, gateway="3@4"))["gateway"] == "3@4" and "java_pid" not in summary(good))
    # ANOTHER OWNER IS ONE THAT RUNS AS ITSELF (2026-12-15: the owner's pid, dead with the supervisor, was given to a conhost.exe and the next owner refused to start)
    import subprocess
    me = procs.me()
    old_reading = lambda f: procs.running(procs.of(f["pid"]))                       # the code before: a recorded pid judged by whoever holds it now (this rig plays the stranger)
    younger = {"owner": procs.said(procs.Proc(me.pid, me.born - 10_000_000))}       # recorded a second before the process holding that pid now was born
    chk("a recorded owner whose pid another, younger process holds now: no one (the owner starts)", other_owner(younger) is None)
    chk("...the old reading, a bare pid judged by whoever holds it now, called that stranger an owner (red)", old_reading({"pid": me.pid}))
    chk("a bare pid (the record before) names no one, and neither does this process itself", other_owner({"pid": me.pid, "owner": str(me.pid)}) is None and other_owner({"owner": procs.said(me)}) is None and other_owner(None) is None)
    kid = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)", "gateway.py", "--own"])
    try:
        kp = procs.of(kid.pid)                                                     # the Popen holds its handle: the pid is this child's
        other = other_owner({"owner": procs.said(kp)})
        words = owner_words(kp) if other else ""
        chk("a recorded owner that runs as itself is another owner, said with its pid@moment, its start and its command line, and what resumes ours",
            other == kp and procs.said(kp) in words and "gateway.py --own" in words and "ours starts when it ends" in words, words)
    finally:
        kid.kill(); kid.wait()
    chk("...and once it ended, no one", other_owner({"owner": procs.said(kp)}) is None)
    print("RESULT:", "ALL PASS" if ok else "FAILURES")
    return ok


if __name__ == "__main__":
    sys.exit(0 if _selftest() else 1)
