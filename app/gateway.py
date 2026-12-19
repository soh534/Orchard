# -*- coding: utf-8 -*-
"""THE CLIENT PORTAL GATEWAY AND ITS SESSION HAVE ONE OWNER (2026-09-29).

Before this, the session between the trader machine and IBKR's paper account had no owner: the gateway's Java ran under the
supervisor, this module's login ladder ran inside the trader every round, seven ibind clients across the trader and the app
server each kept the session alive with a thread of their own, three pollers asked the gateway's status, and the supervisor ended
the gateway it had not started on every restart of its own. One drop became a storm - 1,660 logins to the paper account in four
days, 2,210 unauthorised runs in one day - and every restart touched the session again.

Now ONE process owns it: `python app/gateway.py --own`, the supervisor's gateway child. Its duties, nothing else:

  the Java      IBKR's Client Portal Gateway (Java and the vendor's unpacked zip, both provisioned here, once) is started by the code's own
                command (java_command) on THE CODE'S SETTINGS (settings_text: the vendor's root\\conf.yaml with the code's port, ips.allow
                127.0.0.1 alone, and CORS for the gateway's own origin alone), a file of its own name written at that start beside the
                vendor's (root\\conf.orchard.yaml), with its console in a FILE (.local/ibkr/gateway-java.log), so it outlives this process.
                A listener not started so - another command line, a settings file other than the code's now, or one written after it was
                born - is not adopted: it is replaced (not_ours). Once each gateway answers, the owner asks it through every non-loopback
                address of this machine and the gateway must refuse that peer (answers_only_here): the fact's only_here. While it does
                not, the machine's layer is read behind the checks every MACHINE_EVERY_S (machine_layer: library/let_in.py, whether this
                computer's firewall keeps other computers out at the port for the program that listens). THE GATEWAY IS THE PROCESS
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
VENDOR_CONF = "conf.yaml"                             # the vendor's settings, in the unpacked root folder, as the zip holds them: read, never written
CONF = "conf.orchard.yaml"                            # THE CODE'S SETTINGS, beside the vendor's: written at every start, the one file the Java is started on
GW_MAIN = "ibgroup.web.core.clientportal.gw.GatewayStart"
GW_JAR = Path("dist") / "ibgroup.web.core.iblink.router.clientportal.gw.jar"

CHECK_S = 30.0                                        # the owner looks at the session this often
TICKLE_S = 60.0                                       # one keep-alive a minute while authenticated (IBKR's own guidance; the session lapses after ~6 quiet minutes)
REINIT_WAIT_S = 20.0                                  # a re-initialised brokerage session gets this long to become authenticated before the login page
LOGIN_GAP_S = 60.0                                    # never two logins closer than this, whatever the status says between them
BACKOFF_S = (60.0, 120.0, 300.0, 600.0, 900.0)        # after the n-th failed login in a row
START_GRACE_S = 120.0                                 # a gateway just started gets this long to answer before a miss counts
DOWN_MISSES = 10                                      # checks in a row with nothing answering before the gateway process is replaced (~5 minutes)
MACHINE_EVERY_S = 120.0                               # the machine's layer is read again this often while the gateway's own layer says NOT (one read MEASURED 2026-12-19: 4.7-6.6 s, ~5 s of one core in its PowerShell, behind the check)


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


# ---- THE GATEWAY'S SETTINGS ARE THE CODE'S (2026-12-19) ---------------------------------------------------------------------------
# The vendor's root\conf.yaml lets any 192.* peer use the signed-in session (ips.allow) and any web page read its replies (cors
# origin.allowed "*"). Read in its jar: the Java has no setting for the address it listens on (Config's keys: listenPort, listenSsl, ips,
# cors, ...; GatewayVerticle listens on the port alone, every address), so the peer rule (ips) is the lowest layer the vendor offers; and it
# loads its settings as a classpath resource named by --conf (default conf.yaml) - bin\run.bat takes its argument only for the classpath
# folder, so `run.bat root\other.yaml` would run on root\conf.yaml. The code therefore starts the Java with its own command line.
class Unreadable(ValueError):
    """The vendor's settings file is not one whose blocks the code can read: nothing is written and nothing started."""


def own_origin(port):
    """The gateway's own origin as the vendor's CORS reads it (a regular expression, vert.x's CorsHandler): the login page, served by the
    gateway at https://localhost:<port>/, posts with that Origin; no other origin is allowed at all (one that is not refused 403)."""
    return r"https://(localhost|127\.0\.0\.1):%d" % port


def settings_text(vendor, port):
    """THE CODE'S SETTINGS, pure: the vendor's conf.yaml text -> the text the Java is started on. Every line of the vendor's stays as it
    is but three root blocks, each replaced whole: listenPort (the code's port), cors (the gateway's own origin alone, no credentials) and
    ips (allow 127.0.0.1 alone, deny an empty list - SEEN 2026-12-19: with no deny key the vendor's validator lets every peer in). Raises Unreadable when the text's root blocks cannot be read:
    tabs, a line left of the root, a root line that is no key, or listenPort, cors or ips not exactly once (listenPort one line, cors and
    ips with children)."""
    lines = str(vendor).replace("\r\n", "\n").split("\n")
    if lines and lines[-1] == "":
        lines = lines[:-1]

    def indent(line):
        return len(line) - len(line.lstrip(" "))
    body = [i for i, ln in enumerate(lines) if ln.strip() and not ln.lstrip().startswith("#")]
    if not body:
        raise Unreadable("the vendor's %s is empty" % VENDOR_CONF)
    if any("\t" in lines[i][:indent(lines[i]) + 1] for i in body):
        raise Unreadable("the vendor's %s indents with tabs" % VENDOR_CONF)
    root = indent(lines[body[0]])
    keys = []                                             # (name, its line)
    for i in body:
        if indent(lines[i]) < root:
            raise Unreadable("line %d of the vendor's %s stands left of its root" % (i + 1, VENDOR_CONF))
        if indent(lines[i]) == root:
            head = lines[i].strip()
            if ":" not in head or head.startswith("-"):
                raise Unreadable("line %d of the vendor's %s is no key: %r" % (i + 1, VENDOR_CONF, head[:40]))
            keys.append((head.split(":", 1)[0].strip(), i))
    ends = {i: (keys[k + 1][1] if k + 1 < len(keys) else len(lines)) for k, (_n, i) in enumerate(keys)}
    pad = " " * root
    blocks = {}
    for name in ("listenPort", "cors", "ips"):
        at = [i for n, i in keys if n == name]
        if len(at) != 1:
            raise Unreadable("the vendor's %s holds %d root key%s %s, not one" % (VENDOR_CONF, len(at), "" if len(at) == 1 else "s", name))
        kids = [j for j in range(at[0] + 1, ends[at[0]]) if lines[j].strip() and not lines[j].lstrip().startswith("#")]
        rest = lines[at[0]].split(":", 1)[1].strip()
        if name == "listenPort" and (kids or not rest.isdigit()):
            raise Unreadable("the vendor's %s has a listenPort that is not one number" % VENDOR_CONF)
        if name != "listenPort" and (rest or not kids):
            raise Unreadable("the vendor's %s has a %s that is not a block" % (VENDOR_CONF, name))
        blocks[at[0]] = (name, " " * (indent(lines[kids[0]]) if kids else root + 4))
    out = []
    i = 0
    while i < len(lines):
        if i in blocks:
            name, kid = blocks[i]
            if name == "listenPort":
                out.append("%slistenPort: %d" % (pad, port))
            elif name == "cors":
                out += ["%scors:" % pad, "%sorigin.allowed: '%s'" % (kid, own_origin(port)), "%sallowCredentials: false" % kid]
            else:
                out += ["%sips:" % pad, "%sallow:" % kid, "%s  - 127.0.0.1" % kid, "%sdeny: []" % kid]
            i = ends[i]
            continue
        out.append(lines[i])
        i += 1
    return "\n".join(out) + "\n"


def java_command(java, gw_dir):
    """THE JAVA'S COMMAND LINE, the code's: the vendor's run.bat's own flags and classpath (the settings' folder first), by absolute paths,
    and --conf naming the code's file - so which file a running Java was started on is in its own command line, a fact of the process."""
    gw = Path(gw_dir)
    cp = os.pathsep.join([str(gw / "root"), str(gw / GW_JAR), str(gw / "build" / "lib" / "runtime" / "*")])
    return [str(java), "-server", "-Dvertx.disableDnsResolver=true", "-Djava.net.preferIPv4Stack=true",
            "-Dvertx.logger-delegate-factory-class-name=io.vertx.core.logging.SLF4JLogDelegateFactory", "-classpath", cp, GW_MAIN, "--conf", CONF]


def not_ours(command, born, command_now, held, text_now, written):
    """WHETHER A LISTENER RUNS ON THE CODE'S SETTINGS, pure: None when it does, else why not, in words. command its command line as the
    system reads it (None: not readable), born its birth and written the code's file's last write (epoch seconds), command_now the code's
    command line now, held the code's file as it lies (None: not there), text_now what the code writes now (None: the vendor's unreadable)."""
    if command is None:
        return "its command line cannot be read"
    if _arguments(command) != _arguments(command_now):
        return "it was not started on the code's settings (its command line: %s)" % command[-160:]
    if held is None:
        return "the code's settings file %s is not there" % CONF
    if text_now is None or held != text_now:
        return "its settings file %s is not what the code writes now" % CONF
    if written is None or born is None or written > born:
        return "its settings file %s was written after it was born" % CONF
    return None


def _arguments(command):
    """A command line's arguments, its program left out and every doubled backslash read as one: the Java on the path (Oracle's javapath)
    is a stub that starts the JDK's java.exe with the same arguments, its backslashes doubled (seen 2026-12-19) - the listener is that child."""
    t = str(command or "").replace("\\\\", "\\").strip()
    if t.startswith('"'):
        return t[t.find('"', 1) + 1:].strip()
    return t.partition(" ")[2].strip()


def judge(p, gw_dir=None, java=None):
    """not_ours for the port's listener p, as the machine holds it now."""
    gw = Path(gw_dir or GW_DIR)
    conf = gw / "root" / CONF
    try:
        held = conf.read_text(encoding="utf-8")
        written = conf.stat().st_mtime
    except OSError:
        held = written = None
    try:
        now = settings_text((gw / "root" / VENDOR_CONF).read_text(encoding="utf-8"), brokers.GATEWAY_PORT)
    except (OSError, Unreadable):
        now = None
    j = java or java_exe()
    return not_ours(procs.command(p), procs.born_at(p), subprocess.list2cmdline(java_command(j, gw)) if j else None, held, now, written)


REFUSED = (404, "Access Denied")                      # the vendor's answer to a peer its ips do not allow, SEEN 2026-12-19 (IBKR's own answer to a status asked with no session is 403 "Error 403 - Access Denied": not this)


def heard_refusal(code, body):
    """Whether a reply is the gateway refusing the peer (pure): exactly its answer to a peer outside ips.allow."""
    return (code, str(body or "").strip()) == REFUSED


def answers_only_here(port, mach=None, asks=None):
    """SEEN: the gateway asked through every address of this machine but loopback and link-local, from that address - its status (an https
    POST of iserver/auth/status) and its websocket (an upgrade of /v1/api/ws) - and it must refuse that peer every time. -> {"seen": True |
    False | None, "words"}: True when every ask was refused (the vendor's refusal, or nothing listening there); False naming each that was
    not (an answer, or an ask ended otherwise: nothing is seen); None when the machine has no address but loopback (nothing to ask from).
    asks {what: fn(address, port) -> (status, body) or raises}: the rig's; else ASKS."""
    import asker
    m = mach or asker.machine()
    outs = sorted(str(a) for a in m.addresses if not a.is_loopback and not a.is_link_local)
    if not outs:
        return {"seen": None, "words": "not asked: this computer has no address but loopback, so nothing else can reach it"}
    answered = []
    for a in outs:
        for what, ask in (asks or ASKS).items():
            try:
                code, body = ask(a, port)
            except ConnectionRefusedError:
                continue                                  # nothing listens there for that peer
            except Exception as ex:
                answered.append("%s from %s: no refusal (%s: %s)" % (what, a, type(ex).__name__, str(ex)[:100]))
                continue
            if not heard_refusal(code, body):
                answered.append("%s from %s: answered %s %s" % (what, a, code, " ".join(str(body or "").split())[:120]))
    if answered:
        return {"seen": False, "words": "NOT - asked through this computer's other addresses, the gateway did not refuse: " + "; ".join(answered)}
    return {"seen": True, "words": "seen: the gateway refused this computer's own asks through %s" % ", ".join(outs)}


def _tls():
    import ssl
    ctx = ssl.create_default_context()
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE                       # the gateway's certificate is the vendor's self-signed one
    return ctx


def _ask_from(address, port, timeout=8):
    """One POST of iserver/auth/status to https://address:port from that same address (its peer is the machine's network address, never loopback)."""
    import http.client
    c = http.client.HTTPSConnection(address, port, timeout=timeout, context=_tls(), source_address=(address, 0))
    try:
        c.request("POST", "/v1/api/iserver/auth/status", body=b"", headers={"Content-Length": "0"})
        r = c.getresponse()
        return r.status, r.read(400).decode("utf-8", "replace")
    finally:
        c.close()


def _ws_from(address, port, timeout=8):
    """One websocket upgrade of /v1/api/ws at address:port from that same address, closed at its answer: (status, its words)."""
    import socket
    s = socket.create_connection((address, port), timeout=timeout, source_address=(address, 0))
    with _tls().wrap_socket(s) as t:
        t.sendall(("GET /v1/api/ws HTTP/1.1\r\nHost: localhost:%d\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
                   "Sec-WebSocket-Key: b3JjaGFyZC1zZWVzLWl0IQ==\r\nSec-WebSocket-Version: 13\r\n\r\n" % port).encode("ascii"))
        head, _, body = t.recv(1000).decode("latin-1").partition("\r\n\r\n")
    line = head.split("\r\n")[0].split(" ", 2)
    return int(line[1]), (body if int(line[1]) != 101 else " ".join(line[2:]))


ASKS = {"the status": _ask_from, "the websocket": _ws_from}


def machine_layer(listener, asked=None):
    """THE MACHINE'S LAYER for the gateway: whether this computer lets another computer in at the gateway's port for THE PROGRAM THAT
    LISTENS there - the listener's own image (procs.program), read as of this read - (library/let_in.py, read-only) -> {"kept_out": True |
    False | None, "words", "secs"}. No listener, or one whose image cannot be read, is not known: never kept out. asked: the rig's."""
    import let_in
    if listener is None:
        return {"kept_out": None, "words": "no process listens at the gateway's port: the program that listens is not known", "secs": 0.0}
    prog = procs.program(listener)
    if not prog:
        return {"kept_out": None, "words": "the program of the process listening at the gateway's port (%s) could not be read" % procs.said(listener), "secs": 0.0}
    return (asked or let_in.asked)(brokers.GATEWAY_PORT, prog)


def _behind(fn):
    """fn run on a thread of its own -> a Future: the owner's check never waits on it (a daemon: an owner that exits leaves it)."""
    import concurrent.futures
    import threading
    fut = concurrent.futures.Future()

    def run():
        try:
            fut.set_result(fn())
        except BaseException as ex:
            fut.set_exception(ex)
    threading.Thread(target=run, daemon=True, name="the machine's layer").start()
    return fut


def write_settings(gw_dir=None, port=None):
    """The code's file written from the vendor's, at a start: the path, or Unreadable raised before anything is written."""
    gw = Path(gw_dir or GW_DIR)
    text = settings_text((gw / "root" / VENDOR_CONF).read_text(encoding="utf-8"), port or brokers.GATEWAY_PORT)
    fileio.write_text(gw / "root" / CONF, text)
    return gw / "root" / CONF


def start_java(log=say):
    """The Java, started by the code's command on the settings the code writes at this start, with its console in a file and in its own
    process group: it outlives this owner (a terminate of the owner leaves it running), and the next owner adopts it from the port when it
    runs on the code's settings. Returns the Java as a Proc, read while the Popen holds its handle."""
    java = ensure_java(log); ensure_gateway(log)
    conf = write_settings()                              # Unreadable: raised here, nothing started
    JAVA_LOG.parent.mkdir(parents=True, exist_ok=True)
    try:
        fileio.roll(JAVA_LOG)
    except Exception:
        pass
    flags = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0) | getattr(subprocess, "CREATE_NO_WINDOW", 0)
    with open(JAVA_LOG, "ab") as out:
        out.write(("\n---- started %s by the owner %s on %s ----\n" % (stamp(time.time()), procs.said(procs.me()), conf)).encode("utf-8"))
        p = subprocess.Popen(java_command(java, GW_DIR), cwd=str(GW_DIR), stdout=out, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, creationflags=flags)
    launch = procs.of(p.pid)                             # the Popen holds the handle: the pid is this Java's
    log("gateway: started on %s (the Java %s, console: %s)" % (conf, procs.said(launch), JAVA_LOG))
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
    its birth on the wall clock (epoch seconds - the clock `now` and since_epoch are read from), start_fn() the launch, stop_fn([Proc]),
    judge_fn(p) None when the listener runs on the code's settings, else why not (not_ours), seen_fn() what answers_only_here saw,
    machine_fn(p) the machine's layer for the listener p (machine_layer), behind(fn) -> a Future of fn run where the check does not wait (_behind)."""

    def __init__(self, status_fn, listener_fn, running_fn, born_fn, start_fn, stop_fn, login_fn, reinit_fn, tickle_fn, judge_fn, seen_fn, machine_fn, log=say, fact=None, write_fn=None, behind=None):
        self.status_fn, self.listener_fn, self.running_fn, self.born_fn = status_fn, listener_fn, running_fn, born_fn
        self.start_fn, self.stop_fn, self.login_fn, self.reinit_fn, self.tickle_fn = start_fn, stop_fn, login_fn, reinit_fn, tickle_fn
        self.judge_fn, self.seen_fn, self.machine_fn, self.behind = judge_fn, seen_fn, machine_fn, behind or _behind
        self.reading = None                               # THE READ OF THE MACHINE'S LAYER under way or ended and not taken: {"for": the gateway (Proc) it was asked for, "began": the check's clock, "job": its Future}
        self.last_read = None                             # (the gateway, when) the last read for it began: the next for that gateway begins MACHINE_EVERY_S after
        self.judged = None                                # the listener last judged to run on the code's settings (this owner's memory: every owner judges anew)
        self.log = log
        self.write_fn = write_fn or S.write
        self.f = {k: v for k, v in dict(fact or {}).items() if k in S.FIELDS and k not in ("epoch", "at")}   # the fact's own fields: anything else a record holds is no part of it
        self.f.setdefault("generation", 0)
        self.f.setdefault("logins", 0)
        self.f.setdefault("fails", 0)
        self.f.setdefault("misses", 0)
        self.f.setdefault("drops", [])
        self.f["owner"] = procs.said(procs.me())
        self.f["only_here"] = None                        # not seen by this owner yet: every owner sees its gateway anew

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

    # -- the gateway runs on the code's settings, and is seen to answer this computer only
    def _replaced_if_not_ours(self, held, st, now):
        """A listener not judged before is judged: one not running on the code's settings is replaced at once (stopped and started: a new
        session, its one login) -> True when it was replaced."""
        if held is None or held == self.judged:
            return False
        why = self.judge_fn(held)
        if why is None:
            self.judged = held
            self.f["only_here"] = None                    # a gateway not seen yet
            return False
        self.log("owner: the gateway on the port (%s) is not adopted - %s" % (procs.said(held), why))
        self._apply("restart", "the gateway on the port did not run on the code's settings: " + why, st, now)
        return True

    def _see(self, st, held):
        """Once each judged gateway answers: asked through this machine's other addresses, it must refuse them - the fact's only_here, said."""
        if not st.get("up") or self.f.get("only_here") is not None or self.judged is None or held != self.judged:
            return
        seen = dict(self.seen_fn(), gateway=procs.said(self.judged))
        self.f["only_here"] = seen
        self.log("owner: the gateway answers this computer only: %s" % seen["words"])

    def _see_machine(self, now):
        """THE MACHINE'S LAYER, read while the gateway's own says NOT (only_here seen False) and only then, for THE GATEWAY ONLY_HERE IS OF
        (the listener judged): a read is a fact of (the gateway it was asked for, the moment it began), kept together in self.reading, and its
        answer is taken into only_here's "machine" - stamped with that read's own beginning - only when it was asked for that gateway. Begun
        behind the check (it never waits on it), at once for a gateway seen anew and then every MACHINE_EVERY_S, one at a time per gateway seen;
        its answer taken at the first check after it ends - so a firewall rule given clears the alert within MACHINE_EVERY_S + CHECK_S, and one
        removed raises it again as soon. A read for another gateway (one seen before, under way or ended and not taken) is never this one's
        answer: it is dropped at once and this gateway's read begins - its thread is left to end beside the new one, which it does within
        let_in.ENDS_WITHIN_S (its PowerShell is ended at READ_TIMEOUT_S), so at most two reads run, and only while a gateway is replaced: waiting
        for it instead would hold the new gateway's "not read yet" past its bound. A READ BEGUN ENDS IN AN ANSWER WITHIN let_in.ENDS_WITHIN_S:
        one still under way then is not known, said (an alert), and no second read for the same gateway begins beside it - so "not read yet"
        (no "machine") stands at most ENDS_WITHIN_S + CHECK_S, and an answer read before stands at most as long past its next read's begin."""
        import let_in
        oh = self.f.get("only_here")
        if not oh or oh.get("seen") is not False or self.judged is None:
            return
        gw = self.judged
        if self.reading is not None and self.reading["for"] != gw:
            self.log("owner: a read of this computer's own layer for %s is dropped - the gateway is %s now" % (procs.said(self.reading["for"]), procs.said(gw)))
            self.reading = None
        last = self.last_read[1] if self.last_read is not None and self.last_read[0] == gw else None
        if self.reading is None and (last is None or now - last >= MACHINE_EVERY_S):
            self.reading = {"for": gw, "began": now, "job": self.behind(lambda: self.machine_fn(gw))}
            self.last_read = (gw, now)
        r = self.reading
        if r is None:
            return
        if not r["job"].done():
            if now - r["began"] >= let_in.ENDS_WITHIN_S and not (oh.get("machine") or {}).get("unended"):
                oh["machine"] = {"kept_out": None, "unended": True, "read": stamp(r["began"]),
                                 "words": "this computer's firewall was not read: the read begun %s did not end within %d s" % (stamp(r["began"]), let_in.ENDS_WITHIN_S)}
                self.log("owner: this computer's own layer: %s" % oh["machine"]["words"])
            return
        self.reading = None
        try:
            m = dict(r["job"].result())
        except Exception as ex:
            m = {"kept_out": None, "words": "this computer's firewall could not be read (%s: %s)" % (type(ex).__name__, str(ex)[:200])}
        m["read"] = stamp(r["began"])
        was = oh.get("machine")
        oh["machine"] = m
        if was is None or was.get("kept_out") != m.get("kept_out"):
            self.log("owner: this computer's own layer: %s (read in %ss)" % (m.get("words"), m.get("secs", "?")))

    # -- the start: adopt what answers on the port when it runs on the code's settings, or the one decision
    def begin(self, now):
        st = self.status_fn()
        held = self._observe(st, now)
        if self._replaced_if_not_ours(held, st, now):
            self.write()
            return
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
        self._see(st, held)
        self._see_machine(now)
        self.write()

    # -- one check
    def step(self, now):
        st = self.status_fn()
        held = self._observe(st, now)
        if self._replaced_if_not_ours(held, st, now):
            self.write()
            return "restart"
        self._see(st, held)
        self._see_machine(now)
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
              lambda: do_login(say), lambda: reinit(say), lambda: tickle(say), judge, lambda: answers_only_here(brokers.GATEWAY_PORT), machine_layer, say, fact=f)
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
RIG_VENDOR = (                                        # THE VENDOR'S conf.yaml AS ITS ZIP HOLDS IT, by its structure, written by hand (its password invented)
    '    ip2loc: "US"\n'
    '    proxyRemoteSsl: true\n'
    '    proxyRemoteHost: "https://api.ibkr.com"\n'
    '    listenPort: 5000\n'
    '    listenSsl: true\n'
    '    ccp: false\n'
    '    svcEnvironment: "v1"\n'
    '    sslCert: "vertx.jks"\n'
    '    sslPwd: "rig-invented-zq90"\n'
    '    authDelay: 3000\n'
    '    portalBaseURL: ""\n'
    '    serverOptions:\n'
    '        blockedThreadCheckInterval: 1000000\n'
    '        eventLoopPoolSize: 20\n'
    '    cors:\n'
    '        origin.allowed: "*"\n'
    '        allowCredentials: false\n'
    '    webApps:\n'
    '        - name: "demo"\n'
    '          index: "index.html"\n'
    '    ips:\n'
    '      allow:\n'
    '        - 192.*\n'
    '        - 131.216.*\n'
    '        - 127.0.0.1\n'
    '      deny:\n'
    '        - 212.90.324.10\n')
RIG_JAVA, RIG_GW = r"Java Home\jdk-21\bin\java.exe", r"rig state\ibkr\clientportal.gw"   # folders named relative: the system's are asked of it
RIG_COMMAND = subprocess.list2cmdline(java_command(RIG_JAVA, RIG_GW))
RIG_SETTINGS = settings_text(RIG_VENDOR, 5000)
RIG_VENDOR_COMMAND = ('java  -server -Dvertx.disableDnsResolver=true -Djava.net.preferIPv4Stack=true -Dvertx.logger-delegate-factory-class-name=io.vertx.core.logging.SLF4JLogDelegateFactory '
                      '-classpath "root\\;dist\\ibgroup.web.core.iblink.router.clientportal.gw.jar;build\\lib\\runtime\\*" ibgroup.web.core.clientportal.gw.GatewayStart')   # what bin\run.bat root\conf.yaml runs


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
        self.commands = {self.listener: RIG_COMMAND} if pid else {}     # each listener's command line; the listener here runs on the code's settings
        self.held, self.written = RIG_SETTINGS, born - 1                # the code's file as it lies, and its last write
        self.seen = {"seen": True, "words": "seen: refused"}; self.sees = 0
        self.firewall = {"kept_out": False, "words": "on Public networks the rule 'Java(TM) Platform SE binary' lets this program in", "secs": 2.5}
        self.machine_reads = 0; self.hold = False; self.held_jobs = []; self.machine_for = []

    def machine(self, p):
        self.machine_reads += 1
        self.machine_for.append(p)
        if isinstance(self.firewall, Exception):
            raise self.firewall
        return dict(self.firewall)

    def behind(self, fn):                                               # the rig's thread: at once, or held until the rig ends it (hold)
        import concurrent.futures

        class Held(concurrent.futures.Future):                         # A HELD READ REFUSES TO BE WAITED ON: a check that waits on it fails at once, never hangs the rig
            def result(self, timeout=None):
                if not self.done():
                    raise AssertionError("the check waited on the machine's read while it was under way")
                return super().result(timeout)

            def exception(self, timeout=None):
                if not self.done():
                    raise AssertionError("the check waited on the machine's read while it was under way")
                return super().exception(timeout)
        fut = Held() if self.hold else concurrent.futures.Future()
        if self.hold:
            self.held_jobs.append((fut, fn))
            return fut
        try:
            fut.set_result(fn())
        except Exception as ex:
            fut.set_exception(ex)
        return fut

    def judge(self, p):
        return not_ours(self.commands.get(p), self.born(p), RIG_COMMAND, self.held, RIG_SETTINGS, self.written)

    def see(self):
        self.sees += 1
        return dict(self.seen)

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
        self.commands[self.listener] = RIG_COMMAND                      # the code's command, on the file it wrote just before
        self.held, self.written = RIG_SETTINGS, self.listener.born - 0.5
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
        return Owner(w.status, w.port_owner, running_fn or w.alive, w.born, w.start, w.stop, w.login, w.reinit, w.tickle, w.judge, w.see, w.machine, quiet, fact=fact, write_fn=keep, behind=w.behind)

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
    # 13. THE GATEWAY'S SETTINGS ARE THE CODE'S (2026-12-19)
    import ipaddress
    out_ = RIG_SETTINGS
    kept_lines = [ln for ln in RIG_VENDOR.splitlines() if not any(k in ln for k in ("listenPort", "origin.allowed", "192.*", "131.216.*", "deny:", "212.90.324.10"))]
    chk("THE CODE'S SETTINGS: ips allow 127.0.0.1 alone and deny an empty list (with no deny key the vendor lets every peer in: seen) - no 192.*, no 131.216.*",
        out_.endswith("    ips:\n      allow:\n        - 127.0.0.1\n      deny: []\n") and "192." not in out_ and "131.216" not in out_ and "212.90" not in out_, out_)
    chk("...CORS allows the gateway's own origin alone, never a wildcard, no credentials",
        "        origin.allowed: 'https://(localhost|127\\.0\\.0\\.1):5000'\n        allowCredentials: false\n" in out_ and '"*"' not in out_ and "'*'" not in out_, out_)
    chk("...the port is the code's, and every other line of the vendor's stays as it is, in its order (its password among them)",
        "    listenPort: 5055\n" in settings_text(RIG_VENDOR, 5055) and [ln for ln in out_.splitlines() if ln in kept_lines] == kept_lines and 'sslPwd: "rig-invented-zq90"' in out_)
    chk("...the same from the vendor's text with Windows line ends, and written again from itself it is itself",
        settings_text(RIG_VENDOR.replace("\n", "\r\n"), 5000) == out_ and settings_text(out_, 5000) == out_)
    bad = {"no ips block": RIG_VENDOR.replace("    ips:\n", "    ipz:\n"),
           "two cors blocks": RIG_VENDOR + "    cors:\n        origin.allowed: \"x\"\n",
           "a cors written inline": RIG_VENDOR.replace("    cors:\n        origin.allowed: \"*\"\n        allowCredentials: false\n", "    cors: {origin.allowed: \"*\"}\n"),
           "a listenPort that is no number": RIG_VENDOR.replace("listenPort: 5000", "listenPort: \"5000\""),
           "tabs": RIG_VENDOR.replace("    ccp", "\tccp"),
           "a line left of the root": RIG_VENDOR.replace("    ccp", "ccp"),
           "nothing": ""}
    refused = {}
    for nm, txt in bad.items():
        try:
            settings_text(txt, 5000)
            refused[nm] = None
        except Unreadable as ex:
            refused[nm] = str(ex)
    chk("...a vendor's file whose blocks cannot be read is refused, loudly and by name: %s" % ", ".join(bad), all(refused.values()), refused)
    chk("...the command line names the code's file, the gateway's folder it is given first on the classpath",
        RIG_COMMAND.endswith("%s --conf %s" % (GW_MAIN, CONF)) and ('-classpath "%s\\root;' % RIG_GW) in RIG_COMMAND, RIG_COMMAND)
    born_ = 1_900_000_000.0
    verdicts = {"the vendor's run.bat": not_ours(RIG_VENDOR_COMMAND, born_, RIG_COMMAND, RIG_SETTINGS, RIG_SETTINGS, born_ - 5),
                "the code's, matching": not_ours(RIG_COMMAND, born_, RIG_COMMAND, RIG_SETTINGS, RIG_SETTINGS, born_ - 5),
                "the JDK's child of the javapath stub": not_ours(('"Java Home\\jdk-17\\bin\\java.EXE" ' + subprocess.list2cmdline(java_command(RIG_JAVA, RIG_GW)[1:])).replace("\\", "\\\\"),
                                                                 born_, RIG_COMMAND, RIG_SETTINGS, RIG_SETTINGS, born_ - 5),
                "written after birth": not_ours(RIG_COMMAND, born_, RIG_COMMAND, RIG_SETTINGS, RIG_SETTINGS, born_ + 5),
                "another content": not_ours(RIG_COMMAND, born_, RIG_COMMAND, RIG_SETTINGS.replace("127.0.0.1", "192.*"), RIG_SETTINGS, born_ - 5),
                "the file gone": not_ours(RIG_COMMAND, born_, RIG_COMMAND, None, RIG_SETTINGS, None),
                "unreadable command": not_ours(None, born_, RIG_COMMAND, RIG_SETTINGS, RIG_SETTINGS, born_ - 5),
                "the vendor's unreadable now": not_ours(RIG_COMMAND, born_, RIG_COMMAND, RIG_SETTINGS, None, born_ - 5)}
    chk("WHICH FILE A JAVA RUNS ON IS ITS COMMAND LINE'S: the code's file, matching and older than the Java, is ours (also as the JDK's java.exe the javapath stub starts, its backslashes doubled: seen); the vendor's run.bat, a file written after birth, "
        "another content, no file, an unreadable command line are not",
        verdicts["the code's, matching"] is None and verdicts["the JDK's child of the javapath stub"] is None and all(v for k, v in verdicts.items() if k not in ("the code's, matching", "the JDK's child of the javapath stub")) and "not started on the code's settings" in verdicts["the vendor's run.bat"]
        and "written after it was born" in verdicts["written after birth"], verdicts)
    w = _World(pid=601); w.commands[w.listener] = RIG_VENDOR_COMMAND
    o = owner(w, fact=rec(generation=4)); o.begin(T0)
    chk("ADOPTION: an authenticated Java on the vendor's file is not adopted - ended as the Proc the table gave, a gateway started at once, the drop said",
        w.stops == 1 and w.ended[:1] == [procs.Proc(601, w.ended[0].born)] and w.starts == 1 and o.f["phase"] == "starting" and "did not run on the code's settings" in o.f["drops"][-1]["why"], (w.stops, w.ended, w.starts, o.f["phase"], o.f["drops"][-1:]))
    run(o, w, T0, START_GRACE_S + CHECK_S * 2)
    chk("...the new one runs on the code's file: adopted by the next checks, one login, generation 5, seen once", o.f["phase"] == "authenticated" and w.logins == 1 and o.f["generation"] == 5 and w.stops == 1 and w.sees == 1, (o.f["phase"], w.logins, o.f["generation"], w.stops, w.sees))
    w = _World(pid=602); o = owner(w, fact=rec(generation=4)); o.begin(T0); run(o, w, T0, CHECK_S * 3)
    chk("...a Java on the code's file, its content what the code writes now, written before its birth: adopted - nothing ended, started or logged in, the generation kept",
        w.stops == 0 and w.starts == 0 and w.logins == 0 and o.f["generation"] == 4 and w.sees == 1, (w.stops, w.starts, w.logins, o.f["generation"], w.sees))
    w = _World(pid=603); w.written = w.listener.born + 30; o = owner(w, fact=rec(generation=4)); o.begin(T0)
    chk("...its file written after the Java was born: not adopted, replaced", w.stops == 1 and w.starts == 1 and "written after it was born" in o.f["drops"][-1]["why"], o.f["drops"][-1:])
    w = _World(pid=604); w.held = RIG_SETTINGS.replace("        - 127.0.0.1\n", "        - 192.*\n        - 127.0.0.1\n"); o = owner(w, fact=rec(generation=4)); o.begin(T0)
    chk("...its file not what the code writes now: not adopted, replaced", w.stops == 1 and w.starts == 1 and "not what the code writes now" in o.f["drops"][-1]["why"], o.f["drops"][-1:])
    w = _World(pid=605); o = owner(w, fact=rec(generation=4)); o.begin(T0); run(o, w, T0, CHECK_S)
    w.listener = procs.Proc(606, T0 + 10); w.running.add(w.listener); w.commands[w.listener] = RIG_VENDOR_COMMAND
    run(o, w, T0 + CHECK_S, CHECK_S)
    chk("...a listener that takes the port later on the vendor's file is replaced at the next check", w.stops == 1 and w.ended[:1] == [procs.Proc(606, T0 + 10)] and w.starts == 1, (w.stops, w.ended, w.starts))
    # the seen-check: through every address of this machine but loopback, the gateway must refuse the peer
    m_ = asker_machine = __import__("asker").Machine(frozenset({"localhost"}), frozenset(ipaddress.ip_address(a) for a in ("192.168.200.4", "2001:db8::3", "fe80::1", "127.0.0.1")))
    asked = []

    def refusing(a, port_):
        asked.append(a)
        if ":" in a:
            raise ConnectionRefusedError(10061, "refused")
        return REFUSED

    def answering(a, port_):
        return 401, '{"authenticated":false,"competing":false,"connected":false,"message":"","MAC":"00:00:00:00:00:00"}'
    s_seen = answers_only_here(5000, mach=m_, asks={"the status": refusing, "the websocket": refusing})
    asked_seen = list(asked)
    s_not = answers_only_here(5000, mach=m_, asks={"the status": answering, "the websocket": refusing})
    s_ws = answers_only_here(5000, mach=m_, asks={"the status": refusing, "the websocket": lambda a, p: (101, "Switching Protocols")})
    s_ibkr = answers_only_here(5000, mach=m_, asks={"the status": lambda a, p: (403, "Error 403 - Access Denied"), "the websocket": refusing})
    s_none = answers_only_here(5000, mach=asker_machine._replace(addresses=frozenset({ipaddress.ip_address("127.0.0.1"), ipaddress.ip_address("::1")})), asks={"the status": answering})
    s_hung = answers_only_here(5000, mach=m_, asks={"the status": lambda a, p: (_ for _ in ()).throw(TimeoutError("timed out"))})
    chk("SEEN: every non-loopback address asked from itself (link-local and loopback not), the vendor's refusal or no listener there - seen",
        s_seen["seen"] is True and sorted(asked_seen) == ["192.168.200.4", "192.168.200.4", "2001:db8::3", "2001:db8::3"] and "192.168.200.4" in s_seen["words"], (s_seen, asked_seen))
    chk("...the gateway answering such a peer (its session's status) - NOT, naming the ask, the address and what answered",
        s_not["seen"] is False and s_not["words"].startswith("NOT") and "the status from 192.168.200.4: answered 401" in s_not["words"] and "authenticated" in s_not["words"], s_not)
    chk("...its websocket upgraded for such a peer (the vendor's ips do not guard it: seen 2026-12-19) - NOT", s_ws["seen"] is False and "the websocket from 192.168.200.4: answered 101" in s_ws["words"], s_ws)
    chk("...IBKR's own refusal of a sessionless status (403 'Error 403 - Access Denied') is the gateway forwarding the ask, never its refusal - NOT", s_ibkr["seen"] is False and "answered 403" in s_ibkr["words"], s_ibkr)
    chk("...an ask that ends in no refusal (no answer in time) is no seeing - NOT, said", s_hung["seen"] is False and "TimeoutError" in s_hung["words"], s_hung)
    chk("...the owner's own asks are the status and the websocket, each from the address it asks through", ASKS == {"the status": _ask_from, "the websocket": _ws_from}, ASKS)
    chk("...no address but loopback on the machine - nothing to ask from, said so", s_none["seen"] is None and "no address but loopback" in s_none["words"], s_none)
    w = _World(pid=607); w.seen = s_not; o = owner(w, fact=rec(generation=4)); o.begin(T0); run(o, w, T0, CHECK_S * 3)
    chk("...the owner sees its gateway once and the fact says what it saw, naming the gateway", w.sees == 1 and o.f["only_here"]["seen"] is False and o.f["only_here"]["gateway"] == procs.said(w.listener)
        and S.summary(dict(o.f, epoch=time.time(), age_s=0))["only_here"]["seen"] is False, o.f.get("only_here"))
    w = _World(up=False, pid=None); o = owner(w); o.begin(T0)
    chk("...nothing is seen of a gateway not answering yet", w.sees == 0 and o.f["only_here"] is None, (w.sees, o.f.get("only_here")))
    # 14. THE MACHINE'S LAYER (2026-12-19): read while the gateway's own says NOT, at MACHINE_EVERY_S, behind the check
    oth = lambda o_: S.others(o_.f.get("only_here"))
    w = _World(pid=608); w.seen = s_ws; o = owner(w, fact=rec(generation=4)); o.begin(T0)
    chk("THE MACHINE'S LAYER: the gateway's NOT and the firewall letting in - read at once, the fact says so, others NOT kept out naming the rule",
        w.machine_reads == 1 and o.f["only_here"]["machine"]["kept_out"] is False and oth(o)["kept_out"] is False and "'Java(TM) Platform SE binary'" in oth(o)["words"]
        and o.f["only_here"]["machine"]["read"] == stamp(T0), (w.machine_reads, o.f["only_here"].get("machine"), oth(o)))
    t = run(o, w, T0, MACHINE_EVERY_S * 3)
    chk("...each read is asked for the listener of the check that began it", w.machine_for and set(w.machine_for) == {w.listener}, w.machine_for)
    chk("...read again every MACHINE_EVERY_S, no oftener (%d reads in %ds)" % (w.machine_reads, MACHINE_EVERY_S * 3), w.machine_reads == 4, w.machine_reads)
    w.firewall = {"kept_out": True, "words": "on Public networks the rule 'Orchard: this computer only' blocks the port", "secs": 2.5}
    t0_ = t; t = run(o, w, t, MACHINE_EVERY_S + CHECK_S)
    chk("...the rule given: within one cadence the firewall keeps others out - no alert, the words saying which layer",
        oth(o)["kept_out"] is True and "kept out by this computer's firewall" in oth(o)["words"] and "'Orchard: this computer only'" in oth(o)["words"], (t - t0_, oth(o)))
    w.firewall = {"kept_out": False, "words": "on Public networks the rule 'Java(TM) Platform SE binary' lets this program in", "secs": 2.5}
    t = run(o, w, t, MACHINE_EVERY_S + CHECK_S)
    chk("...the rule removed: within one cadence NOT again", oth(o)["kept_out"] is False and "NOT kept out" in oth(o)["words"], oth(o))
    w.firewall = PermissionError("Access is denied")
    t = run(o, w, t, MACHINE_EVERY_S + CHECK_S)
    chk("...a read that raises is not known, in its words - never kept out", oth(o)["kept_out"] is False and o.f["only_here"]["machine"]["kept_out"] is None and "Access is denied" in oth(o)["words"], oth(o))
    w = _World(pid=609); o = owner(w, fact=rec(generation=4)); o.begin(T0); run(o, w, T0, 3600)
    chk("...the gateway's own layer refusing everyone: the machine's is never read (an hour of checks)", w.machine_reads == 0 and "machine" not in o.f["only_here"] and oth(o)["kept_out"] is True, (w.machine_reads, o.f["only_here"]))
    import let_in
    w = _World(pid=610); w.seen = s_ws; w.hold = True; o = owner(w, fact=rec(generation=4)); o.begin(T0)
    t = run(o, w, T0, (let_in.ENDS_WITHIN_S - 1) // CHECK_S * CHECK_S)     # every check before the bound
    unread = oth(o)
    chk("...a read under way never holds the check (its held read fails a check that waits on it): the checks go on (tickles), no second read "
        "begins beside it, and NOT READ YET is not known yet - no alert", len(w.held_jobs) == 1 and w.machine_reads == 0 and w.tickles >= 1
        and "machine" not in o.f["only_here"] and unread["kept_out"] is None and "being read" in unread["words"], (len(w.held_jobs), w.tickles, unread, o.f["only_here"]))
    t = run(o, w, t, CHECK_S)
    chk("...NOT READ YET CANNOT OUTLAST ITS BOUND: a read still under way at let_in.ENDS_WITHIN_S (%ds) is not known at the first check after it - the alert, "
        "in its words - and still no second read beside it" % let_in.ENDS_WITHIN_S,
        oth(o)["kept_out"] is False and o.f["only_here"]["machine"]["kept_out"] is None and "did not end within" in oth(o)["words"] and len(w.held_jobs) == 1, (oth(o), len(w.held_jobs)))
    w.firewall = {"kept_out": True, "words": "kept out", "secs": 2.5}
    fut_, fn_ = w.held_jobs.pop(); fut_.set_result(fn_())
    run(o, w, t, CHECK_S)
    chk("...its answer taken at the first check after it ends", oth(o)["kept_out"] is True and len(w.held_jobs) == 0, (oth(o), len(w.held_jobs)))
    # A READ IS OF THE GATEWAY IT WAS ASKED FOR: another listener on the code's command takes the port while a read for the first is held
    # under way (A) or has ended and is not taken yet (B) - by a check (step) and by the start's own path (begin)
    def moved_while_read(enter, ended):
        w = _World(pid=700); w.seen = s_ws; w.hold = True; o = owner(w, fact=rec(generation=4)); o.begin(T0)
        if ended:
            w.held_jobs[0][0].set_result({"kept_out": True, "words": "kept out (asked for 700)", "secs": 2.5})
        w.listener = procs.Proc(701, T0 + 10); w.running |= {w.listener}; w.commands[w.listener] = RIG_COMMAND
        w.held, w.written = RIG_SETTINGS, w.listener.born - 0.5
        try:
            getattr(o, enter)(T0 + 30)
        except Exception as ex:
            return w, o, "%s: %s" % (type(ex).__name__, ex)
        return w, o, None
    for enter in ("step", "begin"):
        w, o, crash = moved_while_read(enter, ended=False)
        oh_ = o.f.get("only_here") or {}
        chk("A READ IS OF ITS GATEWAY (%s), A: a read for the listener before still under way when another is seen - no crash; the read for the one "
            "seen begins at once, the one before is dropped; not read yet, no alert" % enter, crash is None and oh_.get("gateway") == procs.said(w.listener)
            and "machine" not in oh_ and len(w.held_jobs) == 2 and S.others(oh_)["kept_out"] is None, (crash, oh_, len(w.held_jobs)))
        if crash is None and len(w.held_jobs) == 2:
            fut_, fn_ = w.held_jobs[1]; fut_.set_result(fn_())
            o.step(T0 + 60)
            chk("...the new read was asked for the listener seen, and its answer is taken stamped with its own beginning",
                w.machine_for == [w.listener] and o.f["only_here"].get("machine", {}).get("read") == stamp(T0 + 30) and S.others(o.f["only_here"])["kept_out"] is False,
                (w.machine_for, o.f["only_here"].get("machine")))
        w, o, crash = moved_while_read(enter, ended=True)
        oh_ = o.f.get("only_here") or {}
        chk("A READ IS OF ITS GATEWAY (%s), B: a read for the listener before ended and not taken when another is seen - never the new one's "
            "answer: no 'machine', the read for the one seen begun at once" % enter, crash is None and oh_.get("gateway") == procs.said(w.listener)
            and "machine" not in oh_ and len(w.held_jobs) == 2 and S.others(oh_)["kept_out"] is None, (crash, oh_, len(w.held_jobs)))
    me_ = procs.me(); asked_ = []
    m_me = machine_layer(me_, asked=lambda port, prog: asked_.append((port, prog)) or {"kept_out": True, "words": "x", "secs": 0.0})
    m_gone, m_none = machine_layer(procs.Proc(me_.pid, me_.born + 1), asked=lambda port, prog: asked_.append(prog)), machine_layer(None, asked=lambda port, prog: asked_.append(prog))
    chk("THE PROGRAM JUDGED IS THE LISTENER'S OWN IMAGE (procs.program): asked at the gateway's port for that very program; no listener, or one whose "
        "image cannot be read (its pid under another moment), is not known and nothing is asked", asked_ == [(brokers.GATEWAY_PORT, procs.program(me_))] and m_me["kept_out"] is True
        and m_gone["kept_out"] is None and "could not be read" in m_gone["words"] and m_none["kept_out"] is None and "no process listens" in m_none["words"], (asked_, m_gone, m_none))
    w = _World(pid=611); w.seen = s_ws; o = owner(w, fact=rec(generation=4)); o.begin(T0)
    keep(o.f)
    chk("...the fact with the machine's layer is one the session fact holds (written as the real write writes it)", written[-1]["only_here"]["machine"]["kept_out"] is False, written[-1].get("only_here"))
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
