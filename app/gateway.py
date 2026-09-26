# -*- coding: utf-8 -*-
"""THE CLIENT PORTAL GATEWAY AS CODE (2026-09-25): IBKR's Java gateway
is what a PAPER account is reached through (the self-service OAuth console refuses the paper login), and it needs a browser login
every day (its session ends at IBKR's midnight, New York). A trader machine should not need a person for any of that, so this
module owns the gateway end to end - a machine becomes a trader by running app\\trader.bat once:

  ensure_java()          Java present, or Microsoft's OpenJDK 21 installed through winget (one elevation prompt, once)
  ensure_gateway()       IBKR's clientportal.gw.zip downloaded and unpacked under .local/ibkr/clientportal.gw/ (10 MB, once)
  start()                the gateway launched detached (bin\\run.bat root\\conf.yaml), its output to .local/ibkr/gateway.log,
                         if nothing answers on the port yet
  status()               iserver/auth/status -> {authenticated, connected}
  login()                a headless Chromium (Playwright) does the localhost login page: the Paper switch, the paper username and
                         password from .local/ibkr/paper_login.json - a file the owner fills once by hand (never in git, never
                         in chat) - and waits for "Client login succeeds"
  ensure_authenticated() start -> status -> re-initialise a lapsed brokerage session -> log in again if the session ended

The trader calls ensure_authenticated() before every IBKR cycle and once an hour in --loop, so the daily lapse is the process's
business, not a person's. Everything here is loud: a missing credentials file, a login that does not land, a gateway that will not
start are errors with the next step in them.

  python app/gateway.py --ensure      everything above, then the status
  python app/gateway.py --status
  python app/gateway.py --set-login   type the paper username and password once (stored in .local/ibkr/paper_login.json);
                                      writes the adapter's paper config (.local/ibkr/paper.json: this gateway, port 5000) if absent
"""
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
import paths

IBKR = paths.STATE / "ibkr"
GW_DIR = IBKR / "clientportal.gw"
GW_ZIP = IBKR / "clientportal.gw.zip"
GW_URL = "https://download2.interactivebrokers.com/portal/clientportal.gw.zip"
LOGIN_FILE = IBKR / "paper_login.json"
LOG = IBKR / "gateway.log"


def cfg():
    p = IBKR / "paper.json"
    if not p.exists():
        return {"gateway": True, "port": 5000}
    return json.loads(p.read_text(encoding="utf-8"))


def port():
    return int(cfg().get("port", 5000))


def base():
    return "https://localhost:%d/v1/api/" % port()


# ---- java and the gateway files -------------------------------------------------------------------------------------------
def java_exe():
    if shutil.which("java"):
        return shutil.which("java")
    for pat in (r"C:\Program Files\Microsoft\jdk-*\bin\java.exe", r"C:\Program Files\Eclipse Adoptium\*\bin\java.exe", r"C:\Program Files\Java\*\bin\java.exe"):
        hits = sorted(glob.glob(pat))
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


def is_up():
    try:
        _get("iserver/auth/status", "POST", timeout=4)
        return True
    except Exception:
        return False


def status():
    """{authenticated, connected} - both False when nothing answers."""
    try:
        code, d = _get("iserver/auth/status", "POST")
        if not isinstance(d, dict):
            return {"authenticated": False, "connected": False}
        return {"authenticated": bool(d.get("authenticated")), "connected": bool(d.get("connected")), "competing": bool(d.get("competing"))}
    except Exception:
        return {"authenticated": False, "connected": False}


def port_owner(port_):
    """The pid listening on port_ (netstat), or None."""
    try:
        r = subprocess.run(["netstat", "-ano", "-p", "TCP"], capture_output=True, text=True, timeout=20)
    except Exception:
        return None
    for ln in r.stdout.splitlines():
        f = ln.split()
        if len(f) >= 5 and f[0] == "TCP" and f[1].endswith(":%d" % port_) and f[3] == "LISTENING":
            try:
                return int(f[4])
            except ValueError:
                return None
    return None


def gateway_pids():
    """Every Java on this machine running the Client Portal Gateway, by pid (the process list; a stray that failed to bind counts)."""
    ps = ("Get-CimInstance Win32_Process -Filter \"Name like 'java%'\" | Where-Object { $_.CommandLine -like '*clientportal*' } "
          "| Select-Object -ExpandProperty ProcessId")
    try:
        r = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", ps], capture_output=True, text=True, timeout=30)
        return [int(x) for x in r.stdout.split() if x.strip().isdigit()]
    except Exception:
        return []


def stop_pid(pid):
    subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], capture_output=True, text=True, timeout=30)


_STARTED_AT = 0.0                                     # when this process last started a gateway: one still coming up holds the port before it answers and is NOT hung
_START_LOCK = __import__("threading").Lock()


def start(log=print):
    """The gateway up and answering. A gateway that holds the port but does not answer is HUNG (the desktop 2026-09-27: a window
    spawned every four minutes, each unable to bind): it is stopped, every stray gateway Java with it, and a fresh one started
    without a console of its own. One we started ourselves within the last two minutes is still coming up: waited for, not stopped
    (the second check of the same round killed a healthy newborn, 2026-09-27 04:59 JST)."""
    with _START_LOCK:
        owner = port_owner(port())
        for pid in [pid for pid in gateway_pids() if pid != owner]:  # a stray is wrong whether or not the gateway answers (the desktop 2026-09-27: it had recovered, the strays stayed)
            log("gateway: stopping a stray gateway Java (pid %d) that does not hold port %d" % (pid, port()))
            stop_pid(pid)
        if is_up():
            return True
        if owner and time.time() - _STARTED_AT < 120:
            log("gateway: pid %d is the gateway started %.0f s ago - waiting for it" % (owner, time.time() - _STARTED_AT))
            for _ in range(60):
                time.sleep(1.0)
                if is_up():
                    return True
            raise RuntimeError("the gateway started %.0f s ago still does not answer on port %d - see %s" % (time.time() - _STARTED_AT, port(), LOG))
        return _start_fresh(owner, log)


def _start_fresh(owner, log):
    global _STARTED_AT
    if owner:
        log("gateway: pid %d holds port %d but does not answer - stopping it" % (owner, port()))
        stop_pid(owner)
        for _ in range(15):
            time.sleep(1.0)
            if port_owner(port()) is None:
                break
        else:
            raise RuntimeError("port %d is still held by pid %s after stopping it" % (port(), port_owner(port())))
    ensure_java(log); ensure_gateway(log)
    log("gateway: starting (log: %s)" % LOG)
    env = dict(os.environ)
    jdir = str(Path(java_exe()).parent)
    env["PATH"] = jdir + os.pathsep + env.get("PATH", "")
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)   # no console of its own: a console child of a detached parent used to get a fresh window
    with open(LOG, "ab") as out:
        subprocess.Popen(["cmd", "/c", "bin\\run.bat", "root\\conf.yaml"], cwd=str(GW_DIR), stdout=out, stderr=out, stdin=subprocess.DEVNULL, env=env, creationflags=flags)
    _STARTED_AT = time.time()
    for _ in range(60):
        time.sleep(1.0)
        if is_up():
            return True
    raise RuntimeError("the gateway did not answer on port %d within a minute - see %s" % (port(), LOG))


def _selftest():
    """The port owner is found by netstat: a socket this process listens on names this process."""
    import socket
    srv = socket.socket(); srv.bind(("127.0.0.1", 0)); srv.listen(1)
    p_ = srv.getsockname()[1]
    got = port_owner(p_)
    srv.close()
    ok = got == os.getpid() and port_owner(p_) is None
    print(("PASS " if ok else "FAIL ") + "port_owner: a listening socket of this process names this pid, and none once closed", got, os.getpid())
    print("RESULT:", "ALL PASS" if ok else "FAILURES")
    return ok


def set_login():
    import getpass
    IBKR.mkdir(parents=True, exist_ok=True)
    u = input("paper username: ").strip(); p = getpass.getpass("paper password: ")
    LOGIN_FILE.write_text(json.dumps({"username": u, "password": p}), encoding="utf-8")
    print("stored in", LOGIN_FILE)
    pj = IBKR / "paper.json"                                     # the adapter's per-machine config: this gateway, this port (a fresh machine had none - desktop 2026-09-25)
    if not pj.exists():
        pj.write_text(json.dumps({"gateway": True, "port": 5000}) + "\n", encoding="utf-8")
        print("paper config written:", pj)


def login(log=print):
    """The gateway's login page, driven headless: the Paper switch, the credentials, then "Client login succeeds"."""
    if not LOGIN_FILE.exists():
        raise RuntimeError("no %s - run `python app/gateway.py --set-login` once and type the paper username and password" % LOGIN_FILE)
    cred = json.loads(LOGIN_FILE.read_text(encoding="utf-8"))
    from playwright.sync_api import sync_playwright
    url = "https://localhost:%d/" % port()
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
        user.fill(cred["username"]); pg.fill("input[name=password]", cred["password"])
        btn = pg.query_selector(".xyz-button-login") or pg.query_selector("button[type=submit]") or pg.query_selector("button.btn-primary")
        if btn is None:
            b.close(); raise RuntimeError("the login page has no submit button - IBKR changed the page")
        btn.click()
        ok = False
        for _ in range(60):
            time.sleep(1.0)
            try:
                txt = pg.content()
            except Exception:                                    # the page mid-navigation (Playwright refuses to read it): look again next second
                continue
            if "Client login succeeds" in txt:
                ok = True; break
            skip = pg.query_selector(".ibkey-promo-skip")
            if skip is not None:
                skip.click()
            if "Authentication failed" in txt or "Invalid username" in txt:
                b.close(); raise RuntimeError("IBKR refused the paper login: check %s (the paper password is 6-8 characters with a number)" % LOGIN_FILE)
        b.close()
    if not ok:
        raise RuntimeError("the login page did not say 'Client login succeeds' within a minute")
    for _ in range(20):
        time.sleep(1.5)
        if status().get("authenticated"):
            return True
    raise RuntimeError("logged in, but the session did not become authenticated")


def tickle():
    """IBKR's keep-alive: a session with no request for ~6 minutes lapses; the trader loop calls this every few minutes."""
    try:
        _get("tickle", "POST", timeout=8)
        return True
    except Exception:
        return False


def ensure_authenticated(log=print):
    """The whole ladder: the gateway up, the session authenticated - re-initialised when only lapsed, logged in again when ended."""
    start(log)
    st = status()
    if st.get("authenticated"):
        tickle()
        return st
    if st.get("connected"):
        try:
            _get("iserver/auth/ssodh/init", "POST", {"publish": True, "compete": True}, timeout=20)
        except Exception:
            pass
        for _ in range(10):
            time.sleep(1.5)
            st = status()
            if st.get("authenticated"):
                log("gateway: the brokerage session was re-initialised"); return st
    log("gateway: logging in as the paper user")
    login(log)
    return status()


if __name__ == "__main__":
    if "--selftest" in sys.argv:
        sys.exit(0 if _selftest() else 1)
    if "--set-login" in sys.argv:
        set_login(); sys.exit(0)
    if "--status" in sys.argv:
        print(json.dumps({"up": is_up(), **status(), "java": java_exe(), "gateway": str(GW_DIR), "login_file": LOGIN_FILE.exists()})); sys.exit(0)
    if "--ensure" in sys.argv:
        print(json.dumps(ensure_authenticated())); sys.exit(0)
    print(__doc__)
