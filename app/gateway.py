# -*- coding: utf-8 -*-
"""THE CLIENT PORTAL GATEWAY AND ITS SESSION HAVE ONE OWNER (2026-09-29).

Before this, the session between the trader machine and IBKR's paper account had no owner: the gateway's Java ran under the
supervisor, this module's login ladder ran inside the trader every round, seven ibind clients across the trader and the app
server each kept the session alive with a thread of their own, three pollers asked the gateway's status, and the supervisor ended
the gateway it had not started on every restart of its own. One drop became a storm - 1,660 logins to the paper account in four
days, 2,210 unauthorised runs in one day - and every restart touched the session again.

Now ONE process owns it: `python app/gateway.py --own`, the supervisor's gateway child. Its duties, nothing else:

  the Java      IBKR's Client Portal Gateway (bin\\run.bat root\\conf.yaml, Java on the path; both provisioned here, once) is started
                with its console in a FILE (.local/ibkr/gateway-java.log), so it outlives this process. THE GATEWAY IS THE PROCESS
                LISTENING ON ITS PORT, derived at every check and never recorded for a decision: the owner that comes next adopts
                whatever answers there - a supervisor restart costs no login - and a listener born after the recorded session
                became authenticated cannot hold that session, so the generation moves. A gateway that answers nothing for
                DOWN_MISSES checks in a row is replaced (the port's listener and the last launch ended, each as itself: the one
                kill in the system).
  the session   every CHECK_S: iserver/auth/status. Authenticated: one tickle every TICKLE_S, nothing else. Lost while connected:
                ONE ssodh/init (the brokerage session re-initialised) and REINIT_WAIT_S to land. Ended: the login page, headless,
                at most once per LOGIN_GAP_S and, after a failure, after BACKOFF_S[n] - never while the status says authenticated.
  the fact      library/brokers/session.py: .local/state/session.json, written every check and every transition - the phase, the
                generation (+1 each time the session becomes authenticated after it was not), since when, the login record, the
                owner, the gateway and the last launch as procs.said (pid@moment), the last drops. The trader, the app server and the supervisor's page READ it and nothing else.
  its own code  `git rev-parse HEAD` every minute; moved = exit 3 (the supervisor respawns it; the Java and the session stay).
  the login     the paper account's login is two settings (brokers.paper_login: IBKR_PAPER_USERNAME, IBKR_PAPER_PASSWORD - lines of the
                checkout's .env, never in git, never in chat), read at each login and never said; not given (or given in part), the login
                fails naming the settings and .env, and the fact and this log say so. The gateway's port is the code's (brokers.GATEWAY_PORT).

  python app/gateway.py --own          run the owner (the supervisor's child)
  python app/gateway.py --status       the fact, and the gateway's live answer
  python app/gateway.py --selftest     the rigs: the owner's decisions on a constructed gateway (a steady session, a drop while
                                       connected, a session that ended, a login that keeps failing, a flapping status, a dead
                                       gateway, adoption, a gateway nobody started, the first start over a record of bare pids,
                                       a launch whose pid another process holds now), the stop, and port_owner
"""
import ctypes
import glob
import json
import os
import shutil
import subprocess
import sys
import time
import urllib.request
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT / "library"))
import fileio
import paths
import procs
from brokers import session as S
import brokers
import env  # noqa: E402,F401                        # where this process stands: where its starter named it, else a session's own (env.stand_as)

IBKR = paths.IBKR
GW_DIR = IBKR / "clientportal.gw"
GW_ZIP = IBKR / "clientportal.gw.zip"
GW_URL = "https://download2.interactivebrokers.com/portal/clientportal.gw.zip"
JAVA_LOG = IBKR / "gateway-java.log"                  # the Java's console (its request trace is under clientportal.gw/logs, /log/gateway-own)

CHECK_S = 30.0                                        # the owner looks at the session this often
TICKLE_S = 60.0                                       # one keep-alive a minute while authenticated (IBKR's own guidance; the session lapses after ~6 quiet minutes)
REINIT_WAIT_S = 20.0                                  # a re-initialised brokerage session gets this long to become authenticated before the login page
LOGIN_GAP_S = 60.0                                    # never two logins closer than this, whatever the status says between them
BACKOFF_S = (60.0, 120.0, 300.0, 600.0, 900.0)        # after the n-th failed login in a row
START_GRACE_S = 120.0                                 # a gateway just started gets this long to answer before a miss counts
DOWN_MISSES = 10                                      # checks in a row with nothing answering before the gateway process is replaced (~5 minutes)


def say(msg):
    print(str(msg), flush=True)                       # the supervisor stamps and keeps every line (.local/logs/gateway.log)


def stamp(t):
    return time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(t))


def base():
    return "https://localhost:%d/v1/api/" % brokers.GATEWAY_PORT


# ---- processes -----------------------------------------------------------------------------------------------------------------
# ---- java and the gateway files -------------------------------------------------------------------------------------------
def java_exe():
    if shutil.which("java"):
        return shutil.which("java")
    for vendor in ("Microsoft\\jdk-*", "Eclipse Adoptium\\*", "Java\\*"):         # where the JDK installers put it, under the system's own Program Files
        hits = sorted(glob.glob(os.path.join(os.environ["ProgramFiles"], vendor, "bin", "java.exe")))
        if hits:
            return hits[-1]
    return None


def ensure_java(log=print):
    j = java_exe()
    if j:
        return j
    log("gateway: no Java - installing Microsoft's OpenJDK 21 through winget (an elevation prompt appears once)")
    subprocess.run(["winget", "install", "--id", "Microsoft.OpenJDK.21", "--accept-package-agreements", "--accept-source-agreements", "--silent"], check=False)
    j = java_exe()
    if not j:
        raise RuntimeError("Java did not install: install a JDK 21 (adoptium.net or winget Microsoft.OpenJDK.21) and run again")
    return j


def ensure_gateway(log=print):
    if (GW_DIR / "bin" / "run.bat").exists():
        return GW_DIR
    IBKR.mkdir(parents=True, exist_ok=True)
    log("gateway: downloading IBKR's Client Portal Gateway (%s)" % GW_URL)
    urllib.request.urlretrieve(GW_URL, GW_ZIP)
    with zipfile.ZipFile(GW_ZIP) as z:
        z.extractall(GW_DIR)
    if not (GW_DIR / "bin" / "run.bat").exists():                 # the zip may carry a top folder
        inner = [d for d in GW_DIR.iterdir() if (d / "bin" / "run.bat").exists()]
        if not inner:
            raise RuntimeError("the gateway zip did not unpack to bin/run.bat under %s" % GW_DIR)
        for item in inner[0].iterdir():
            shutil.move(str(item), str(GW_DIR / item.name))
        inner[0].rmdir()
    return GW_DIR


def start_java(log=say):
    """The Java, started with its console in a file and in its own process group: it outlives this owner (a terminate of the owner
    leaves it running), and the next owner adopts it from the port. Returns the launch (cmd /c bin\\run.bat) as a Proc, read while
    the Popen holds its handle; the Java is its child."""
    ensure_java(log); ensure_gateway(log)
    env = dict(os.environ)
    env["PATH"] = str(Path(java_exe()).parent) + os.pathsep + env.get("PATH", "")
    JAVA_LOG.parent.mkdir(parents=True, exist_ok=True)
    try:
        fileio.roll(JAVA_LOG)
    except Exception:
        pass
    flags = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0) | getattr(subprocess, "CREATE_NO_WINDOW", 0)
    with open(JAVA_LOG, "ab") as out:
        out.write(("\n---- started %s by the owner %s ----\n" % (stamp(time.time()), procs.said(procs.me()))).encode("utf-8"))
        p = subprocess.Popen(["cmd", "/c", "bin\\run.bat", "root\\conf.yaml"], cwd=str(GW_DIR), env=env, stdout=out, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, creationflags=flags)
    launch = procs.of(p.pid)                             # the Popen holds the handle: the pid is this launch's
    log("gateway: started (the launch %s, console: %s)" % (procs.said(launch), JAVA_LOG))
    return launch


def stop_java(ends, port_, log=say):
    """THE ONE KILL IN THE SYSTEM: each of `ends` [Proc] - the port's listener as the table named it, the last launch as the fact said
    it - ended with its tree, each only while it is the process read (procs.kill_tree); a pid another process holds now is nobody's
    to end. The port is then waited free."""
    for p_ in ends:
        log("gateway: ending %s (born %s)" % (procs.said(p_), stamp(procs.born_at(p_))))
        procs.kill_tree(p_)
    for _ in range(40):
        if not procs.port_owners(port_):
            return
        time.sleep(0.5)


# ---- the running gateway -----------------------------------------------------------------------------------------------------
def _get(path, method="GET", body=None, timeout=8):
    import requests, urllib3
    urllib3.disable_warnings()
    fn = requests.post if method == "POST" else requests.get
    r = fn(base() + path, json=body, verify=False, timeout=timeout)
    try:
        return r.status_code, r.json()
    except Exception:
        return r.status_code, {"text": r.text[:200]}


def is_up(timeout=10):
    """Something answers on the port (a status request that returns at all - authenticated or not)."""
    try:
        _get("iserver/auth/status", "POST", timeout=timeout)
        return True
    except Exception:
        return False


def live_status(timeout=8):
    """The gateway's answer now: {up, authenticated, connected, competing} - up False when nothing answers; a refusal (401) is up
    with nothing authenticated."""
    try:
        code, d = _get("iserver/auth/status", "POST", timeout=timeout)
    except Exception:
        return {"up": False, "authenticated": False, "connected": False, "competing": False}
    if not isinstance(d, dict):
        return {"up": True, "authenticated": False, "connected": False, "competing": False}
    return {"up": True, "authenticated": bool(d.get("authenticated")), "connected": bool(d.get("connected")), "competing": bool(d.get("competing"))}


def status():
    """{authenticated, connected, competing} - both False when nothing answers (kept for --status and the rigs)."""
    st = live_status()
    return {k: st[k] for k in ("authenticated", "connected", "competing")}


def reinit(log=say):
    """The brokerage session re-initialised on a live SSO session (IBKR's FAQ for a lapsed session): asked, not awaited."""
    try:
        _get("iserver/auth/ssodh/init", "POST", {"publish": True, "compete": True}, timeout=20)
    except Exception as ex:
        log("gateway: ssodh/init did not answer: %s" % str(ex)[:120])


def tickle(log=say):
    try:
        _get("tickle", "POST", timeout=8)
    except Exception as ex:
        log("gateway: tickle did not answer: %s" % str(ex)[:120])


def login(log=say):
    """The gateway's login page, driven headless: the Paper switch, the credentials, then "Client login succeeds", then the status
    saying authenticated. Raises with what the page said when it does not land; the login's settings not given (or given in part) raise
    settings.Missing naming them and the .env, before the page is opened - never a value."""
    cred = brokers.paper_login(needed=True)
    from playwright.sync_api import sync_playwright
    url = "https://localhost:%d/" % brokers.GATEWAY_PORT
    with sync_playwright() as pw:
        b = pw.chromium.launch(headless=True)
        pg = b.new_context(ignore_https_errors=True).new_page()
        pg.goto(url, wait_until="domcontentloaded", timeout=60000)
        pg.wait_for_selector("input[name=password]", timeout=60000)
        toggle = pg.query_selector("label[for=toggle1]")
        if toggle is not None:
            live_on = pg.evaluate("() => { const t = document.querySelector('#toggle1'); return t ? !t.checked : true; }")
            if live_on:
                toggle.click(); time.sleep(0.5)                        # the switch to Paper (the page opens on Live)
        user = pg.query_selector("input[name=user_name]") or pg.query_selector("input[name=username]") or pg.query_selector("input[type=text]")
        if user is None:
            b.close(); raise RuntimeError("the login page has no username field - IBKR changed the page")
        user.fill(cred["IBKR_PAPER_USERNAME"]); pg.fill("input[name=password]", cred["IBKR_PAPER_PASSWORD"])
        btn = pg.query_selector(".xyz-button-login") or pg.query_selector("button[type=submit]") or pg.query_selector("button.btn-primary")
        if btn is None:
            b.close(); raise RuntimeError("the login page has no submit button - IBKR changed the page")
        btn.click()
        ok = False; last_seen = ""
        for _ in range(60):
            time.sleep(1.0)
            try:
                txt = pg.content()
                last_seen = " ".join(pg.evaluate("() => document.body ? document.body.innerText : ''").split())[:240]   # what the page said, for the failure line
            except Exception:                                    # the page mid-navigation (Playwright refuses to read it): look again next second
                continue
            if "Client login succeeds" in txt:
                ok = True; break
            skip = pg.query_selector(".ibkey-promo-skip")
            if skip is not None:
                skip.click()
            if "Authentication failed" in txt or "Invalid username" in txt:
                b.close(); raise RuntimeError("IBKR refused the paper login: check the settings %s (the paper password is 6-8 characters with a number)" % " and ".join(brokers.PAPER_LOGIN))
        b.close()
    if not ok:
        raise RuntimeError("the login page did not say 'Client login succeeds' within a minute - it said: %s" % (last_seen or "(nothing readable)"))
    for _ in range(20):
        time.sleep(1.5)
        if live_status().get("authenticated"):
            return True
    raise RuntimeError("logged in, but the session did not become authenticated")


def _login_said():
    """Whether the paper login is given, in words naming settings alone (--status)."""
    try:
        return "given" if brokers.paper_login() else "not given: put %s in the checkout's .env" % " and ".join("%s=..." % n for n in brokers.PAPER_LOGIN)
    except Exception as ex:
        return str(ex)


def do_login(log=say):
    """login() as the owner sees it: (ok, why)."""
    try:
        login(log)
        return True, ""
    except Exception as ex:
        return False, str(ex)[:300]


# ---- the owner ---------------------------------------------------------------------------------------------------------------------
def decide(st, f, now):
    """THE OWNER'S ONE DECISION PER CHECK, pure: from the gateway's answer st = {up, authenticated, connected} and the fact so far
    -> (action, why). Actions: none, tickle, landed, lost, reinit, login, wait, start, restart."""
    if not st.get("up"):
        started = f.get("java_started_epoch") or 0
        if started and now - started < START_GRACE_S:
            return "wait", "the gateway was started %ds ago - giving it %ds to answer" % (now - started, START_GRACE_S)
        if not f.get("gateway_alive"):
            return "start", "nothing answers on the port, nothing listens there and no launch of ours is alive"
        if f.get("misses", 0) + 1 >= DOWN_MISSES:
            return "restart", "nothing answered %d checks in a row (%.0f s) - the gateway process is replaced" % (DOWN_MISSES, DOWN_MISSES * CHECK_S)
        return "wait", "no answer (%d of %d)" % (f.get("misses", 0) + 1, DOWN_MISSES)
    if st.get("authenticated"):
        if f.get("phase") != "authenticated":
            return "landed", ""
        if now - (f.get("tickle_epoch") or 0) >= TICKLE_S:
            return "tickle", ""
        return "none", ""
    if f.get("phase") == "authenticated":
        return "lost", ("the brokerage session lapsed (still connected)" if st.get("connected") else "the session ended (not connected)")
    if st.get("connected"):
        if (f.get("reinit_epoch") or 0) < (f.get("lost_epoch") or 0):
            return "reinit", "connected but not authenticated: the brokerage session re-initialised once"
        if now - (f.get("reinit_epoch") or 0) < REINIT_WAIT_S:
            return "wait", "re-initialised %ds ago - giving it %ds" % (now - (f.get("reinit_epoch") or 0), REINIT_WAIT_S)
    nxt = f.get("next_login_epoch") or 0
    if now < nxt:
        return "wait", "next login in %ds" % (nxt - now)
    return "login", ("login %d" % ((f.get("logins") or 0) + 1)) + ((" after %d failure%s" % (f["fails"], "" if f["fails"] == 1 else "s")) if f.get("fails") else "")


class Owner:
    """The owner's state and effects. Every effect is injected so the rig runs it on a constructed gateway; --own wires the real ones.
    Every process crosses as a Proc: listener_fn() the port's listener (or None), running_fn(p) whether p runs as itself, born_fn(p)
    its birth on the wall clock (epoch seconds - the clock `now` and since_epoch are read from), start_fn() the launch, stop_fn([Proc])."""

    def __init__(self, status_fn, listener_fn, running_fn, born_fn, start_fn, stop_fn, login_fn, reinit_fn, tickle_fn, log=say, fact=None, write_fn=None):
        self.status_fn, self.listener_fn, self.running_fn, self.born_fn = status_fn, listener_fn, running_fn, born_fn
        self.start_fn, self.stop_fn, self.login_fn, self.reinit_fn, self.tickle_fn = start_fn, stop_fn, login_fn, reinit_fn, tickle_fn
        self.log = log
        self.write_fn = write_fn or S.write
        self.f = {k: v for k, v in dict(fact or {}).items() if k in S.FIELDS and k not in ("epoch", "at")}   # the fact's own fields: anything else a record holds is no part of it
        self.f.setdefault("generation", 0)
        self.f.setdefault("logins", 0)
        self.f.setdefault("fails", 0)
        self.f.setdefault("misses", 0)
        self.f.setdefault("drops", [])
        self.f["owner"] = procs.said(procs.me())

    # -- the fact
    def write(self):
        self.write_fn(self.f)                             # the fact as it stands; self.f is never rebound (a decision in flight keeps mutating it)

    def _phase(self, phase, now, why=""):
        if self.f.get("phase") != phase:
            self.f["phase"] = phase
            self.f["since"] = stamp(now)
            self.f["since_epoch"] = now
        self.f["why"] = why

    def _observe(self, st, now):
        self.f["up"] = bool(st.get("up")); self.f["authenticated"] = bool(st.get("authenticated"))
        self.f["connected"] = bool(st.get("connected")); self.f["competing"] = bool(st.get("competing"))
        self.f["checked"] = stamp(now)
        held = self.listener_fn()                         # THE GATEWAY IS THE PROCESS LISTENING ON ITS PORT, read now (a hung one still listens)
        self.f["gateway"] = procs.said(held) if held is not None else None
        launch = procs.heard(self.f.get("launcher"))
        self.f["gateway_alive"] = held is not None or (launch is not None and bool(self.running_fn(launch)))   # on the port, or our launch still bringing it up - never a second launch beside it
        return held

    # -- the start: adopt what answers on the port, or the one decision
    def begin(self, now):
        st = self.status_fn()
        held = self._observe(st, now)
        if st.get("up"):
            born = self.born_fn(held) if held is not None else None
            who = ("%s, born %s" % (self.f["gateway"], stamp(born))) if born is not None else "its process not readable"
            self.log("owner: adopted the gateway answering on the port (%s) - its console is %s only if that file says a start at that birth" % (who, JAVA_LOG))
            if st.get("authenticated") and self.f.get("phase") == "authenticated":
                if born is None or born > float(self.f.get("since_epoch") or 0):     # born after the recorded session became authenticated: it cannot hold that session
                    self._apply("lost", "the gateway on the port was born after the recorded session began - a new session", st, now)
                    self._apply("landed", "", st, now)
                else:
                    self.f["generation"] = max(1, int(self.f.get("generation") or 1))
                    self.log("owner: its session is the recorded one - %s" % S.phrase(dict(self.f, age_s=0)))
            elif st.get("authenticated"):
                self.log("owner: its session is new to the record")
                self._apply("landed", "", st, now)
            else:
                self.log("owner: its session is not authenticated - the ladder from here")
                self._phase("lost", now, "not authenticated at the owner's start"); self.f["lost_epoch"] = now; self.f["next_login_epoch"] = 0
        else:
            action, why = decide(st, self.f, now)
            self.log("owner: no gateway answers - %s" % (why or action))
            self._apply(action, why, st, now)
        self.write()

    # -- one check
    def step(self, now):
        st = self.status_fn()
        self._observe(st, now)
        action = "none"
        for _ in range(3):                                # a lost session is acted on in the same check (reinit or login), not 30 s later
            action, why = decide(st, self.f, now)
            self._apply(action, why, st, now)
            if action != "lost":
                break
        self.write()
        return action

    def _apply(self, action, why, st, now):
        f = self.f
        if action == "none":
            return
        if action == "tickle":
            self.tickle_fn(); f["tickle_epoch"] = now
            return
        if action == "landed":
            how = "by itself"
            if f.get("login_epoch") and (f.get("login_epoch") or 0) >= (f.get("lost_epoch") or 0):
                how = "after the login"
            elif f.get("reinit_epoch") and (f.get("reinit_epoch") or 0) >= (f.get("lost_epoch") or 0):
                how = "after the re-initialisation"
            f["generation"] = int(f.get("generation") or 0) + 1
            f["fails"] = 0; f["misses"] = 0; f["tickle_epoch"] = now
            if f.get("drops") and f["drops"][-1].get("back") is None:
                f["drops"][-1]["back"] = stamp(now); f["drops"][-1]["how"] = how
                f["drops"][-1]["blind_s"] = round(now - (f.get("lost_epoch") or now))
            self._phase("authenticated", now, "")
            self.log("owner: session authenticated (generation %d) %s" % (f["generation"], how))
            return
        if action == "lost":
            f["lost_epoch"] = now
            f["drops"] = (f.get("drops") or [])[-19:] + [{"lost": stamp(now), "why": why, "back": None}]
            was = f.get("since") or "?"
            self._phase("lost", now, why)
            self.log("owner: session lost - %s (it was authenticated since %s)" % (why, was))
            return
        if action == "reinit":
            f["reinit_epoch"] = now
            self._phase("reinit", now, why)
            self.log("owner: " + why)
            self.reinit_fn()
            return
        if action == "login":
            f["logins"] = int(f.get("logins") or 0) + 1
            f["login_epoch"] = now
            f["next_login_epoch"] = now + LOGIN_GAP_S      # whatever happens next, not another login within the gap
            self._phase("logging in", now, why)
            self.log("owner: " + why)
            self.write()                                    # the phase is readable while the page is driven (up to ~90 s)
            ok, said = self.login_fn()
            f["login"] = {"at": stamp(now), "ok": bool(ok), "why": said}
            if ok:
                f["fails"] = 0
                self.log("owner: the login page confirmed - the session should be authenticated at the next check")
            else:
                f["fails"] = int(f.get("fails") or 0) + 1
                wait = max(LOGIN_GAP_S, BACKOFF_S[min(f["fails"] - 1, len(BACKOFF_S) - 1)])
                f["next_login_epoch"] = now + wait
                self._phase("lost", now, "login %d failed: %s" % (f["logins"], said))
                self.log("owner: login failed (%d in a row): %s - next try in %ds" % (f["fails"], said, wait))
            return
        if action == "wait":
            if not st.get("up"):
                f["misses"] = int(f.get("misses") or 0) + 1
                if f.get("phase") == "authenticated":       # the gateway stopped answering under a live session: a drop, from now
                    f["lost_epoch"] = now
                    f["drops"] = (f.get("drops") or [])[-19:] + [{"lost": stamp(now), "why": "the gateway stopped answering", "back": None}]
                    self.log("owner: the gateway stopped answering (it was authenticated since %s)" % (f.get("since") or "?"))
                if f.get("phase") != "starting":
                    self._phase("down", now, why)
                else:
                    f["why"] = why
            return                                         # up and waiting (a backoff, a re-initialisation landing): the phase's own words stand
        if action in ("start", "restart"):
            if action == "restart":
                self.stop_fn([p_ for p_ in (self.listener_fn(), procs.heard(f.get("launcher"))) if p_ is not None])
                if f.get("drops") and f["drops"][-1].get("back") is None:
                    f["drops"][-1]["why"] = f["drops"][-1]["why"] + "; " + why
                else:
                    f["drops"] = (f.get("drops") or [])[-19:] + [{"lost": stamp(now), "why": "the gateway was replaced: " + why, "back": None}]
                    f["lost_epoch"] = now
            self.log("owner: " + why)
            f["gateway"] = None; f["gateway_alive"] = True
            f["java_started_epoch"] = now; f["misses"] = 0
            f["launcher"] = procs.said(self.start_fn())
            self._phase("starting", now, why)
            return


def check(o, now, log=None):
    """One check of the owner's loop, its outcome said (rounds.said): a check that raises is said and tried again at the next check, and is
    the loop's word at once - the supervisor's alert 'gateway failing' until a check passes."""
    import rounds
    log = log or say
    try:
        o.step(now)
    except Exception as ex:
        why = "%s: %s" % (type(ex).__name__, str(ex)[:300])
        log("owner: %s - next check" % why)
        rounds.said("gateway", why)
        return False
    rounds.said("gateway", None)
    return True


def own():
    f = S.read()
    other = S.other_owner(f)                             # the supervisor does not start us while one runs (its `blocked`); this is the race between its look and our start
    if other is not None:
        say("not started: " + S.owner_words(other)); sys.exit(2)
    o = Owner(live_status, lambda: (procs.port_owners(brokers.GATEWAY_PORT) or [None])[0], procs.running, procs.born_at, lambda: start_java(say), lambda ends: stop_java(ends, brokers.GATEWAY_PORT, say),
              lambda: do_login(say), lambda: reinit(say), lambda: tickle(say), say, fact=f)
    born = procs.head(ROOT)
    o.begin(time.time())
    say("owner up (%s, code %s): %s" % (o.f["owner"], (born or "?")[:7], S.phrase(dict(o.f, age_s=0))))
    last_head = time.time()
    while True:
        time.sleep(CHECK_S)
        check(o, time.time())
        if time.time() - last_head >= 60:
            last_head = time.time()
            h = procs.head(ROOT)
            if born and h and h != born:
                say("owner: code changed (%s -> %s) - exiting 3 for the supervisor; the gateway and its session stay" % (born[:7], h[:7]))
                sys.exit(3)


# ---- rigs -----------------------------------------------------------------------------------------------------------------------------
class _World:
    """A constructed gateway: what it answers, its processes as Procs (births on the wall clock, epoch seconds), and a count of everything
    done to it. The port's listener stays while it hangs (up False): only a stop or its death takes it."""

    def __init__(self, up=True, auth=True, conn=True, pid=111, born=1_800_000_000.0 - 7200):
        self.up, self.auth, self.conn = up, auth, conn
        self.listener = procs.Proc(pid, born) if pid else None
        self.running = {self.listener} if pid else set()
        self.ended = []
        self.logins = self.reinits = self.starts = self.stops = self.tickles = 0
        self.login_ok = True; self.reinit_works = True; self.flap = False; self.calls = 0

    def status(self):
        self.calls += 1
        auth = self.auth if not self.flap else (self.calls % 2 == 0)
        return {"up": self.up, "authenticated": auth and self.up, "connected": self.conn and self.up, "competing": False}

    def port_owner(self):
        return self.listener

    def alive(self, p):
        return p in self.running

    def born(self, p):
        return p.born

    def start(self):
        self.starts += 1
        launch = procs.Proc(9000 + self.starts, 1_900_000_000.0 + self.starts)
        self.listener = procs.Proc((self.listener.pid if self.listener else 100) + 1, 1_900_000_000.0 + self.starts)
        self.running |= {launch, self.listener}
        self.up = True; self.auth = False; self.conn = False
        return launch

    def stop(self, ends):
        self.stops += 1; self.ended += list(ends)
        for p_ in ends:
            self.running.discard(p_)
            if p_ == self.listener:
                self.listener = None; self.up = False

    def login(self):
        self.logins += 1
        if self.login_ok:
            self.auth = True; self.conn = True
            return True, ""
        return False, "the login page did not say 'Client login succeeds' within a minute - it said: nope"

    def reinit(self):
        self.reinits += 1
        if self.reinit_works:
            self.auth = True

    def tickle(self):
        self.tickles += 1


def _selftest():
    import socket
    import subprocess
    import scratch
    import rounds
    started_on = paths.STATE
    left = rounds.held(started_on)                       # the state this rig was started on: its rounds as they lie, compared at the end
    ok = True

    def chk(nm, cond, note=""):
        nonlocal ok
        ok = ok and bool(cond)
        print(("PASS " if cond else "FAIL "), nm, note)
    quiet = lambda m: None
    written = []

    def keep(f):                                          # the rig's fact stays in memory; a field the fact does not hold is refused as the real write refuses it
        stray = sorted(set(f) - S.FIELDS)
        if stray:
            raise ValueError("the session fact holds no field %s" % stray)
        written.append(dict(f))

    def owner(w, fact=None, running_fn=None):
        return Owner(w.status, w.port_owner, running_fn or w.alive, w.born, w.start, w.stop, w.login, w.reinit, w.tickle, quiet, fact=fact, write_fn=keep)

    def run(o, w, t0, seconds):
        t = t0
        while t < t0 + seconds:
            t += CHECK_S
            o.step(t)
        return t
    T0 = 1_800_000_000.0
    me = procs.me()

    def rec(**kw):                                        # a record of an authenticated session that began an hour before T0; the worlds' listeners were born two hours before
        return dict({"phase": "authenticated", "since": "x", "since_epoch": T0 - 3600}, **kw)
    # 1. a gateway nobody started answers, authenticated, and the record is empty: adopted - no stop, no start, no login; generation 1; then steady
    w = _World(); o = owner(w); o.begin(T0)
    chk("a gateway nobody started is adopted from the port: nothing ended, nothing started, no login, generation 1, the gateway said as pid@moment",
        w.stops == 0 and w.starts == 0 and w.logins == 0 and o.f["generation"] == 1 and o.f["phase"] == "authenticated" and o.f["gateway"] == procs.said(w.listener), str((w.stops, w.starts, w.logins, o.f.get("gateway"))))
    tk0 = w.tickles; t = run(o, w, T0, 600)
    chk("steady for ten minutes: about ten tickles, no login, no start", 9 <= w.tickles - tk0 <= 11 and w.logins == 0 and w.starts == 0, str((w.tickles - tk0, w.logins, w.starts)))
    w = _World(auth=False, conn=False); o = owner(w); o.begin(T0); run(o, w, T0, CHECK_S)
    chk("...one that answers not authenticated is adopted too, and the ladder logs in - nothing ended, nothing started", w.stops == 0 and w.starts == 0 and w.logins == 1, str((w.stops, w.starts, w.logins)))
    # 2. adoption: the record's session authenticated, the listener born before it began -> no login, no start, the generation kept
    w = _World(pid=222); o = owner(w, fact=rec(generation=7, logins=3)); o.begin(T0)
    chk("adoption: an authenticated gateway born before the recorded session began holds that session - generation 7 stays, nothing started, nothing logged in",
        w.starts == 0 and w.stops == 0 and w.logins == 0 and o.f["generation"] == 7 and o.f["phase"] == "authenticated")
    w2 = _World(pid=223, born=T0 - 60); o2 = owner(w2, fact=rec(generation=7, logins=3)); o2.begin(T0)
    chk("...one born after the recorded session began cannot hold it: a new session, generation 8, the drop said - still nothing started, ended or logged in",
        o2.f["generation"] == 8 and o2.f["phase"] == "authenticated" and "born after" in o2.f["drops"][-1]["why"] and w2.starts == 0 and w2.stops == 0 and w2.logins == 0, str((o2.f["generation"], o2.f["drops"][-1:])))
    # 3. a drop while connected: one re-initialisation, no login, generation +1
    w.auth = False; t = run(o, w, T0, CHECK_S)
    chk("lost while connected: re-initialised once in the same check", w.reinits == 1 and w.logins == 0 and o.f["phase"] == "reinit", str((w.reinits, w.logins, o.f["phase"])))
    t = run(o, w, t, CHECK_S)
    chk("the re-initialised session lands: generation 8, the drop closed with how and the blind time", o.f["phase"] == "authenticated" and o.f["generation"] == 8 and o.f["drops"][-1]["how"] == "after the re-initialisation" and o.f["drops"][-1]["back"], str(o.f["drops"][-1:]))
    # 4. a session that ended (not connected): one login, generation +1
    w.auth = False; w.conn = False; t = run(o, w, t, CHECK_S)
    chk("session ended: one login in the same check, none re-initialised", w.logins == 1 and w.reinits == 1 and o.f["logins"] == 4, str((w.logins, w.reinits, o.f["logins"])))
    t = run(o, w, t, CHECK_S)
    chk("the login lands: generation 9, the drop closed 'after the login'", o.f["generation"] == 9 and o.f["drops"][-1]["how"] == "after the login", str((o.f["generation"], o.f["drops"][-1:])))
    # 5. a login that keeps failing: the backoff ladder, not a storm
    w.auth = False; w.conn = False; w.login_ok = False; n0 = w.logins
    t = run(o, w, t, 600)
    chk("ten minutes of a failing login: 4 attempts (at 0, 60, 180, 480 s), not 20", w.logins - n0 == 4 and o.f["fails"] == 4 and o.f["phase"] == "lost", str((w.logins - n0, o.f["fails"], o.f["phase"])))
    chk("the fact says when the next login comes and why the last failed", "next login in" in S.phrase(dict(o.f, age_s=0), t) and "nope" in (o.f.get("login") or {}).get("why", ""), S.phrase(dict(o.f, age_s=0), t))
    w.login_ok = True; t = run(o, w, t, 900)
    chk("when the login works again the session lands and the failures reset", o.f["phase"] == "authenticated" and o.f["fails"] == 0 and o.f["generation"] == 10, str((o.f["phase"], o.f["fails"], o.f["generation"])))
    # 6. a flapping status (authenticated every other answer, never connected): at most one login a minute
    w = _World(pid=333, auth=False, conn=False); w.flap = True
    o = owner(w, fact=rec(generation=1)); o.begin(T0)
    run(o, w, T0, 600)
    chk("a flapping status for ten minutes: no more than one login a minute (%d)" % w.logins, 1 <= w.logins <= 11, str(w.logins))
    # 7. a hung gateway (listening, answering nothing): replaced after DOWN_MISSES checks, then the login
    w = _World(pid=444); o = owner(w, fact=rec(generation=2)); o.begin(T0)
    hung = w.listener
    w.up = False; t = run(o, w, T0, CHECK_S * (DOWN_MISSES - 1))
    chk("a gateway answering nothing is not replaced before DOWN_MISSES checks", w.stops == 0 and o.f["phase"] == "down" and o.f["misses"] == DOWN_MISSES - 1, str((w.stops, o.f["phase"], o.f["misses"])))
    t = run(o, w, t, CHECK_S)
    chk("at DOWN_MISSES it is replaced: the port's listener ended as the Proc the table gave, a new launch started and said, the phase 'starting'",
        w.stops == 1 and w.ended == [hung] and w.starts == 1 and o.f["phase"] == "starting" and procs.heard(o.f["launcher"]) == procs.Proc(9001, 1_900_000_001.0), str((w.ended, w.starts, o.f["phase"], o.f.get("launcher"))))
    t = run(o, w, t, START_GRACE_S + CHECK_S * 2)
    chk("the new gateway answers, the login lands, generation 3, the replacement recorded as a drop", o.f["phase"] == "authenticated" and o.f["generation"] == 3 and w.logins == 1 and "replaced" in o.f["drops"][-1]["why"], str((o.f["phase"], o.f["generation"], w.logins, o.f["drops"][-1:])))
    # 8. no gateway at all: started at once; a gateway that died with its launch: started again at once, no waiting for misses
    w = _World(up=False, pid=None); o = owner(w); o.begin(T0)
    chk("no gateway at all at the start: started at once", w.starts == 1 and o.f["phase"] == "starting", str((w.starts, o.f["phase"])))
    w.running = set(); w.listener = None; w.up = False; o.f["java_started_epoch"] = T0 - START_GRACE_S - 1
    run(o, w, T0, CHECK_S)
    chk("a gateway of ours that died is started again at once, without the miss count", w.starts == 2, str(w.starts))
    # 8b. the last launch said in the record, its pid held now by another, younger process (this rig): not ours - started at once, never waited on
    stale = procs.Proc(me.pid, me.born - 10_000_000)
    w = _World(up=False, pid=None); o = owner(w, fact={"phase": "down", "launcher": procs.said(stale), "java_started_epoch": T0 - 3600}, running_fn=procs.running); o.begin(T0)
    chk("a launch whose pid another, younger process holds now is not alive: a gateway is started at once and nothing is ended", w.starts == 1 and w.stops == 0 and o.f["phase"] == "starting", str((w.starts, w.stops, o.f["phase"])))
    chk("...the code before judged that pid by whoever holds it now and waited DOWN_MISSES checks on a stranger (red)", procs.running(procs.of(me.pid)))
    # 9. no login while authenticated, ever
    w = _World(pid=555); o = owner(w, fact=rec(generation=1)); o.begin(T0); run(o, w, T0, 3600)
    chk("an hour authenticated: no login, no re-initialisation, no restart", w.logins == 0 and w.reinits == 0 and w.starts == 0)
    # 10. THE FIRST START OF THIS CODE ON THE MACHINE (2026-12-15's shape): a record of bare pids, its owner's pid held by a younger stranger,
    #     a listener that answers authenticated, born before the recorded session began
    old = {"pid": me.pid, "java_pid": 26232, "launcher_pid": 4242, "java_alive": True, "java_ours": True, "phase": "authenticated", "generation": 5, "logins": 3,
           "since": "2026-12-15 03:21:39", "since_epoch": T0 - 3600, "epoch": T0 - 10, "at": "x", "age_s": 10}
    chk("the first start: the record's bare 'pid' names no owner (the owner starts)", S.other_owner(old) is None)
    chk("...the code before refused on it: 'another owner is alive' of whoever holds that pid now (red)", procs.running(procs.of(old["pid"])))
    w = _World(pid=26232, born=T0 - 7200); del written[:]
    o = owner(w, fact=old); o.begin(T0); run(o, w, T0, CHECK_S * 3)
    bare = {"pid", "java_pid", "launcher_pid", "java_alive", "java_ours"}
    chk("...it adopts the gateway on the port: zero logins, zero stops, zero starts, the generation kept",
        w.logins == 0 and w.stops == 0 and w.starts == 0 and o.f["generation"] == 5 and o.f["phase"] == "authenticated", str((w.logins, w.stops, w.starts, o.f["generation"])))
    chk("...and every record it writes holds no bare field: the owner and the gateway as pid@moment",
        written and all(not (bare & set(r)) for r in written) and written[-1]["owner"] == procs.said(me) and written[-1]["gateway"] == procs.said(w.listener), str(written[-1:]))
    # THE STOP: only the process read, as itself - a pid another process holds now is nobody's to end
    free = socket.socket(); free.bind(("127.0.0.1", 0)); free_port = free.getsockname()[1]; free.close()
    kid = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
    try:
        kp = procs.of(kid.pid)                            # the Popen holds its handle: the pid is this child's
        stop_java([procs.Proc(kp.pid, kp.born - 10_000_000), procs.Proc(me.pid, me.born - 10_000_000)], free_port, quiet)
        chk("the stop handed a pid at another moment ends nothing: the process holding it now (a child, this rig) runs on", procs.running(kp) and procs.running(me))
        stop_java([kp], free_port, quiet)
        chk("...handed the process as read, it ends it", not procs.running(kp) and kid.wait(timeout=10) is not None)
    finally:
        if kid.poll() is None:
            kid.kill(); kid.wait()
    # port_owner (the OS's own table of listeners)
    srv = socket.socket(); srv.bind(("127.0.0.1", 0)); srv.listen(1)
    p_ = srv.getsockname()[1]
    got = procs.port_owners(p_)
    srv.close()
    chk("port_owner: a listening socket of this process names this process (its pid and its moment), and none once closed", got == [procs.me()] and procs.port_owners(p_) == [], str((got, procs.me())))
    # 11. a check that raises is the loop's word at once (rounds), cleared by the next check that passes
    was_state, said_ = paths.STATE, []
    try:
        paths.STATE = Path(scratch.folder(prefix="orchard-gateway-rounds-"))
        bent = type("Bent", (), {"step": lambda self, now: (_ for _ in ()).throw(PermissionError("[WinError 5] Access is denied: 'session.json.tmp'"))})()
        passed = check(bent, T0, log=said_.append)
        chk("a check that raises is said, the loop goes on, and the gateway's round word is failing, in its words",
            passed is False and any("next check" in m for m in said_) and "Access is denied" in rounds.failing().get("gateway", ""), (said_, rounds.failing()))
        w = _World(pid=555); o = owner(w, fact=rec(generation=1)); o.begin(T0)
        chk("...and the next check that passes clears it", check(o, T0 + CHECK_S, log=said_.append) and "gateway" not in rounds.failing(), rounds.failing())
    finally:
        paths.STATE = was_state
    # 12. THE LOGIN IS SETTINGS (2026-12-18): read through brokers.paper_login before any page opens; an old login file is read by nothing
    import settings
    bare_root = Path(scratch.folder(prefix="orchard-gateway-login-"))            # a checkout whose .env gives nothing: the login reads only what this rig plants
    planted = {"IBKR_PAPER_USERNAME": "rig-user-zq81", "IBKR_PAPER_PASSWORD": "rig-pass-zq82"}
    saved_env = {n: os.environ.pop(n, None) for n in settings.NAMES}
    was_login, was_ibkr = brokers.paper_login, paths.IBKR
    try:
        brokers.paper_login = lambda root=None, needed=False: was_login(root=bare_root, needed=needed)
        paths.IBKR = Path(scratch.folder(prefix="orchard-gateway-ibkr-"))
        (paths.IBKR / "paper_login.json").write_text(json.dumps({"username": planted["IBKR_PAPER_USERNAME"], "password": planted["IBKR_PAPER_PASSWORD"]}), encoding="utf-8")
        (paths.IBKR / "paper.json").write_text(json.dumps({"gateway": True, "port": 5000}), encoding="utf-8")
        none_ok, none_why = do_login(quiet)
        os.environ["IBKR_PAPER_USERNAME"] = planted["IBKR_PAPER_USERNAME"]
        part_ok, part_why = do_login(quiet)
        status_part = _login_said()
        os.environ.pop("IBKR_PAPER_USERNAME")
        status_none = _login_said()
    finally:
        brokers.paper_login, paths.IBKR = was_login, was_ibkr
        for n, v in saved_env.items():
            os.environ.pop(n, None)
            if v is not None:
                os.environ[n] = v
    chk("THE LOGIN IS SETTINGS: none given (an old paper_login.json beside, read by nothing) - the login fails before any page, naming both settings and the .env",
        none_ok is False and "IBKR_PAPER_USERNAME" in none_why and "IBKR_PAPER_PASSWORD" in none_why and str(bare_root / ".env") in none_why and "login: not given" in none_why, none_why)
    chk("...given in part: it names the one not given and the one given, and --status says so too",
        part_ok is False and "IBKR_PAPER_PASSWORD is not given (IBKR_PAPER_USERNAME is)" in part_why and "IBKR_PAPER_PASSWORD" in status_part and status_none.startswith("not given"), (part_why, status_part, status_none))
    chk("...and no planted value is in any word said", not [w for w in (none_why, part_why, status_part, status_none) if any(v in w for v in planted.values())])
    chk("THE RIG LEFT THE STATE IT WAS STARTED ON UNTOUCHED: its rounds folder (each word's bytes, or its absence) is as it was at the rig's first line",
        rounds.held(started_on) == left, (left, rounds.held(started_on)))
    print("RESULT:", "ALL PASS" if ok else "FAILURES")
    return ok


if __name__ == "__main__":
    if "--selftest" in sys.argv:
        sys.exit(0 if _selftest() else 1)
    if "--status" in sys.argv:
        print(json.dumps({"fact": S.summary(S.read()), "live": live_status(), "java": java_exe(), "gateway": str(GW_DIR), "login": _login_said()})); sys.exit(0)
    if "--own" in sys.argv:
        own()
    print(__doc__)
