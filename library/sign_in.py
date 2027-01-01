"""THE SIGN-IN: how another device of the owner's is known. What it is in the world: one password the owner sets on this computer, by a command
typed on it; a session, which one device holds after giving that password, until its days are over; and the certificate this computer shows, so
that what passes between the two is read by nobody else. All of it lives under the instance's own state (sign_in/), and nothing of it is a
setting: while no password is set there is no door to sign in at (app/serve.py opens the second listener from `is_set` and nothing else).

  THE PASSWORD is kept as its scrypt hash with a salt of its own, never as itself; it is never printed, logged, or in a path.
  A SESSION is a random word only the device holds - its hash is what is kept - standing while it is unexpired AND was made under the password
    that stands now, so a new password, or none, ends them all with nothing to remember to delete.
  A WRONG PASSWORD COSTS TIME, by what was tried and not by who says so: a peer's fifth wrong in a row begins a wait that doubles to WAIT_MOST_S;
    TOTAL_AN_HOUR wrong from anywhere close the sign-in until the oldest is an hour old. Kept on disk: a landing forgets none. Sessions that stand
    go on meanwhile. ALERT_AT wrong in an hour are said to the owner (guessing).
  A PEER is a private IPv4 address (PEERS) or it is nobody: refused by the socket's own address, before a byte is read. A private address is not
    proof of home - whoever is on a network this computer joins can reach the page, and needs the password.

  python library/sign_in.py --set-password    says what becomes reachable, where and by whom, and how to shut it; then asks the password twice
                          --status            whether it is open, the address, the certificate's fingerprint, the sessions that stand
                          --sign-out-all      ends every session; the password stands
                          --close             removes the password: the door shuts and every session ends
                          --selftest          the rigs"""
import contextlib
import getpass
import hashlib
import hmac
import ipaddress
import os
import secrets
import shutil
import ssl
import subprocess
import sys
import threading
import time
from collections import namedtuple
from pathlib import Path

import env  # noqa: E402,F401                        # where this process stands: where its starter named it, else a session's own (env.stand_as)
import fileio
import paths

N, R, P = 2 ** 16, 8, 2                                # scrypt's cost: about a third of a second here, and 64 MB, a guess
LEAST = 12                                             # the fewest characters a password has
FREE_WRONGS, WAIT_FIRST_S, WAIT_MOST_S = 5, 30, 900    # a peer's wrongs in a row before it waits; its first wait; the longest
TOTAL_AN_HOUR, ALERT_AT = 20, 10                       # wrongs from anywhere in an hour that close the sign-in; that are said to the owner
HOUR, DAY = 3600, 86400
PEERS = tuple(ipaddress.ip_network(n) for n in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "169.254.0.0/16", "127.0.0.0/8"))
CERT_STANDS, CERT_LEFT = 825 * DAY, 30 * DAY           # how long a certificate stands (the longest every browser takes), and how long before its end a new one is made
COOKIE = "__Host-orchard"
Answer = namedtuple("Answer", "token wait")            # the session's word, or None and the seconds until the next try is heard (0: now)
_ONE = threading.Lock()                                # one password is judged at a time: the memory and the time a guess costs are the machine's, once


def home():
    return paths.STATE / "sign_in"


def _read(name, none):
    try:
        return fileio.read_json(home() / name)
    except FileNotFoundError:
        return none


@contextlib.contextmanager
def _held():
    """The records read and written as one, by this process's threads and by the command beside it."""
    home().mkdir(parents=True, exist_ok=True)
    with _ONE, fileio.FileLock(home() / "records.lock"):
        yield


def is_set():
    """Whether a password stands - the one fact the second listener exists by."""
    return _read("password.json", None) is not None


def _hash(password, salt):
    return hashlib.scrypt(password.encode("utf-8"), salt=bytes.fromhex(salt), n=N, r=R, p=P, maxmem=2 ** 28, dklen=32).hex()


def set_password(password):
    """A password in place of the one that stands: every session made under that one ends with it."""
    if len(password) < LEAST:
        raise ValueError("a password has at least %d characters" % LEAST)
    salt = secrets.token_hex(16)
    rec = {"salt": salt, "hash": _hash(password, salt), "id": secrets.token_hex(8), "at": time.time()}
    with _held():
        fileio.write_json(home() / "password.json", rec)
        fileio.write_json(home() / "sessions.json", {})
        fileio.write_json(home() / "wrongs.json", {"peers": {}, "at": []})


def close():
    """No password stands: the door shuts, and with it every session."""
    with _held():
        for name in ("password.json", "sessions.json", "wrongs.json"):
            (home() / name).unlink(missing_ok=True)


def wait_of(wrongs, peer, now):
    """The seconds until a try of `peer` is heard (0: now), from the wrongs kept: its own in a row, and everyone's in the last hour."""
    n, last = wrongs["peers"].get(peer, (0, 0.0))
    own = 0.0 if n < FREE_WRONGS else last + min(WAIT_MOST_S, WAIT_FIRST_S * 2 ** (n - FREE_WRONGS)) - now
    lately = sorted(t for t in wrongs["at"] if now - t < HOUR)
    everyone = lately[-TOTAL_AN_HOUR] + HOUR - now if len(lately) >= TOTAL_AN_HOUR else 0.0
    return max(0.0, own, everyone)


def sign_in(password, peer, stays, now=None):
    """A DEVICE GIVES A PASSWORD: -> Answer(its session's word, 0), the session to stand for `stays` seconds, or Answer(None, the seconds it waits). One that has to wait is not judged at all."""
    now = time.time() if now is None else now
    with _held():
        rec = _read("password.json", None)
        wrongs = _read("wrongs.json", {"peers": {}, "at": []})
        wait = wait_of(wrongs, peer, now)
        if rec is None or wait > 0:
            return Answer(None, wait)
        if not hmac.compare_digest(_hash(password, rec["salt"]), rec["hash"]):
            n, _last = wrongs["peers"].get(peer, (0, 0.0))
            peers = {p: v for p, v in wrongs["peers"].items() if now - v[1] < DAY}
            wrongs = {"peers": dict(peers, **{peer: (n + 1, now)}), "at": [t for t in wrongs["at"] if now - t < HOUR] + [now]}
            fileio.write_json(home() / "wrongs.json", wrongs)
            return Answer(None, wait_of(wrongs, peer, now))
        wrongs["peers"].pop(peer, None)
        fileio.write_json(home() / "wrongs.json", wrongs)
        token = secrets.token_urlsafe(32)
        standing = {k: s for k, s in _read("sessions.json", {}).items() if _stands(s, rec, now)}
        fileio.write_json(home() / "sessions.json", dict(standing, **{_named(token): {"of": rec["id"], "at": now, "until": now + stays}}))
        return Answer(token, 0.0)


def _named(token):
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def _stands(session, rec, now):
    return rec is not None and session["of"] == rec["id"] and now < session["until"]


def stands(token, now=None):
    """Whether a device's word is a session that stands now."""
    if not token:
        return False
    s = _read("sessions.json", {}).get(_named(token))
    return s is not None and _stands(s, _read("password.json", None), time.time() if now is None else now)


def token_of(headers):
    """The session's word a request carries, or None."""
    for line in headers.get_all("Cookie") or []:
        for part in line.split(";"):
            name, _eq, value = part.strip().partition("=")
            if name == COOKIE:
                return value
    return None


def signed(headers):
    """Whether a request is a signed-in device's: what the listener asks of every one (asker.Listener.session)."""
    return stands(token_of(headers))


def cookie(token, stays):
    """The header that gives a browser its session's word, for `stays` seconds (none: it forgets it). Sent over https alone, to this computer's own address
    alone, with no other site's request, and read by no script."""
    return "%s=%s; Path=/; Secure; HttpOnly; SameSite=Strict; Max-Age=%d" % (COOKIE, token, stays)


def sign_out(token):
    with _held():
        fileio.write_json(home() / "sessions.json", {k: s for k, s in _read("sessions.json", {}).items() if k != _named(token)})


def sign_out_all():
    with _held():
        fileio.write_json(home() / "sessions.json", {})


def guessing(now=None):
    """The wrong passwords of the last hour when they are as many as the owner is told of (ALERT_AT), else 0."""
    now = time.time() if now is None else now
    n = sum(now - t < HOUR for t in _read("wrongs.json", {"at": []})["at"])
    return n if n >= ALERT_AT else 0


def is_peer(address):
    """Whether a connection from `address` (the socket's own word) is heard at all: a private IPv4 address."""
    try:
        a = ipaddress.ip_address(address)
    except ValueError:
        return False
    return a.version == 4 and any(a in n for n in PEERS)


# ---------------------------------------------------------------- the certificate ----------
def _openssl():
    """The openssl.exe Git for Windows brings (Git is what Orchard is installed and updated by), or the system's own."""
    git = shutil.which("git")
    for top in Path(git).resolve().parents if git else ():
        for rel in ("usr/bin/openssl.exe", "mingw64/bin/openssl.exe"):
            if (top / rel).is_file():
                return str(top / rel)
    got = shutil.which("openssl")
    if got is None:
        raise ValueError("no openssl is found: it comes with Git for Windows, which Orchard is installed by - install Git, then ask again")
    return got


def make_certificate(names, addresses):
    """This computer's key and certificate, for its `names` and `addresses`: its own word for itself (no authority), good for a server and for nothing
    else - it can sign no other certificate, so a device that trusts it trusts this computer alone."""
    home().mkdir(parents=True, exist_ok=True)
    alt = ["DNS:" + n for n in sorted(names)] + ["IP:" + str(a) for a in sorted(addresses, key=str) if a.version == 4]
    conf, key, cert = home() / "certificate.conf", home() / "key.making", home() / "certificate.making"
    conf.write_text("[req]\nprompt=no\ndistinguished_name=who\nx509_extensions=what\n[who]\nCN=Orchard\n[what]\nbasicConstraints=critical,CA:FALSE\n"
                    "keyUsage=critical,digitalSignature\nextendedKeyUsage=serverAuth\nsubjectAltName=%s\n" % ",".join(alt), encoding="ascii")
    try:
        got = subprocess.run([_openssl(), "req", "-x509", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:prime256v1", "-sha256", "-nodes", "-days", str(CERT_STANDS // DAY),
                              "-config", str(conf), "-keyout", str(key), "-out", str(cert)], capture_output=True, text=True, timeout=60, env=dict(os.environ, OPENSSL_CONF=str(conf)))
        if got.returncode != 0:
            raise ValueError("the certificate was not made: %s" % (got.stderr.strip().splitlines() or ["openssl said nothing"])[-1][:200])
        fileio.replace(key, home() / "key.pem")
        fileio.replace(cert, home() / "certificate.pem")
        fileio.write_json(home() / "certificate.json", {"names": sorted(names), "until": time.time() + CERT_STANDS})
    finally:
        for p in (conf, key, cert):
            p.unlink(missing_ok=True)


def certificate_serves(names, now=None):
    """Whether the certificate that stands names every one of `names` and is not near its end."""
    got = _read("certificate.json", None)
    return got is not None and (home() / "key.pem").exists() and set(names) <= set(got["names"]) and (time.time() if now is None else now) < got["until"] - CERT_LEFT


def certificate_made():
    """When the certificate that stands was made: a listener that reads another moment than the one it began by takes the new one up."""
    return fileio.stat(home() / "certificate.pem").st_mtime_ns


def fingerprint():
    """The certificate's SHA-256, as a browser shows it."""
    der = ssl.PEM_cert_to_DER_cert(fileio.read_text(home() / "certificate.pem"))
    h = hashlib.sha256(der).hexdigest().upper()
    return ":".join(h[i:i + 2] for i in range(0, len(h), 2))


def context():
    """What the listener speaks by: TLS 1.2 or later, this computer's certificate."""
    c = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    c.minimum_version = ssl.TLSVersion.TLSv1_2
    c.load_cert_chain(home() / "certificate.pem", home() / "key.pem")
    return c


# ---------------------------------------------------------------- the command, typed on this computer ----------
def _where():
    """(this computer's names and addresses, the port, the address another device opens)."""
    import asker
    import settings
    import socket
    here, port = asker.machine(), settings.get("SIGN_IN_PORT")
    return here, port, "https://%s:%d/" % (socket.gethostname().lower(), port)


def _said_before():
    """What setting a password opens, in words, before it is set."""
    import let_in
    _here, port, at = _where()
    wall = let_in.asked(port, sys._base_executable)
    return ("Setting a password opens Orchard to other devices on the networks this computer is on.\n"
            "  What:  the pages you explore with - charts, the map, strategies, backtests. Not your account, not your books, not this computer's controls.\n"
            "  Where: %s\n"
            "  Who:   a device on a private network this computer is on, after it gives the password. Anyone on that network can see the sign-in page.\n"
            "  This computer's firewall, for that port: %s\n"
            "         Orchard changes nothing of the firewall.\n"
            "  To shut it: python library/sign_in.py --close" % (at, wall["words"]))


def _command(argv, ask=getpass.getpass, say=print):
    what = argv[0] if argv else ""
    if what == "--set-password":
        here, _port, at = _where()
        _openssl()                                     # missing: said now, before anything is asked or set
        say(_said_before())
        first = ask("A password of at least %d characters (nothing is shown as you type; an empty one sets nothing): " % LEAST)
        if not first:
            say("Nothing was set.")
            return 1
        if first != ask("The same again: "):
            say("The two were not the same: nothing was set.")
            return 1
        if not certificate_serves(here.names):
            make_certificate(here.names, here.addresses)
        set_password(first)
        say("Set. Open %s on the other device. Its browser warns once that it does not know this computer: the certificate's SHA-256 fingerprint there is\n  %s\n"
            "To be asked no more, install %s on that device as a trusted root certificate (it holds no secret)." % (at, fingerprint(), home() / "certificate.pem"))
        return 0
    if what == "--status":
        if not is_set():
            say("Shut: no password is set, and nothing listens for another device.")
            return 0
        rec, now = _read("password.json", None), time.time()
        standing = [s for s in _read("sessions.json", {}).values() if _stands(s, rec, now)]
        import procs
        here = "Open at" if procs.port_owners(_where()[1]) else "A password is set, but nothing listens (is Orchard running?) at"
        say(here + " %s\nThe certificate's SHA-256 fingerprint: %s\nSessions that stand: %d" % (_where()[2], fingerprint(), len(standing)))
        return 0
    if what == "--sign-out-all":
        sign_out_all()
        say("Every device is signed out. The password stands.")
        return 0
    if what == "--close":
        close()
        say("Shut: the password is gone, every device is signed out, and within a few seconds nothing listens for another device.")
        return 0
    say("python library/sign_in.py --set-password | --status | --sign-out-all | --close | --selftest")
    return 2


# ---------------------------------------------------------------- the rigs ----------
def _selftest():
    import scratch
    ok = True

    def chk(name, cond, note=""):
        nonlocal ok
        ok = ok and bool(cond)
        print(("PASS " if cond else "FAIL "), name, "" if cond else str(note)[:600])
    global N
    was_state, was_n = paths.STATE, N
    paths.STATE = Path(scratch.folder(prefix="orchard-sign-in-"))
    right, wrong, T = secrets.token_urlsafe(18), secrets.token_urlsafe(18), 1_900_000_000.0
    try:
        t0 = time.perf_counter()
        first = _hash(right, "00" * 16)
        cost = time.perf_counter() - t0
        chk("a guess costs 64 MB and a good part of a second's tenth at least (scrypt n=2^16, r=8, p=2)", (N, R, P) == (2 ** 16, 8, 2) and cost > 0.05, cost)
        N = 2 ** 10                                    # the rest of the rig is the rule's, not the cost's
        chk("the salt is in the hash: the same password under two salts is two hashes", _hash(right, "00" * 16) != _hash(right, "11" * 16) and first)
        chk("no password is set: nothing is, no session stands and none is made", not is_set() and not stands("x") and not stands(None) and sign_in(right, "10.0.0.1", 30 * DAY, T) == Answer(None, 0.0))
        try:
            set_password("x" * (LEAST - 1))
            short = None
        except ValueError as ex:
            short = str(ex)
        chk("a password under %d characters is refused in words, and none is set" % LEAST, short is not None and str(LEAST) in short and not is_set(), short)
        set_password(right)
        kept = "".join(p.read_text(encoding="utf-8") for p in home().glob("*.json"))
        a = sign_in(right, "10.0.0.1", 30 * DAY, T)
        kept += "".join(p.read_text(encoding="utf-8") for p in home().glob("*.json"))
        chk("the right password gives a session; neither it nor the password is in any file, only their hashes", a.token and a.wait == 0 and right not in kept and a.token not in kept and _named(a.token) in kept)
        chk("the session stands to its last day and not past it; another word never", stands(a.token, T + 30 * DAY - 1) and not stands(a.token, T + 30 * DAY) and not stands(a.token + "x", T) and not stands("", T))
        b = sign_in(right, "10.0.0.2", 30 * DAY, T)
        sign_out(a.token)
        chk("a sign-out ends its own session and no other", not stands(a.token, T) and stands(b.token, T))
        set_password(right)
        chk("A PASSWORD SET AGAIN ENDS EVERY SESSION, the same words or not", not stands(b.token, T))
        c = sign_in(right, "10.0.0.1", 30 * DAY, T)
        old = _read("sessions.json", {})
        set_password(wrong)
        fileio.write_json(home() / "sessions.json", old)   # the sessions as they were: a write that came late
        chk("...a session is its password's own: one left in the file from before does not stand", not stands(c.token, T))
        set_password(right)
        waits = [sign_in(wrong, "10.0.0.9", 30 * DAY, T).wait for _ in range(FREE_WRONGS)]
        chk("FIVE WRONG FROM A PEER AND IT WAITS, and not before", waits[:-1] == [0.0] * (FREE_WRONGS - 1) and waits[-1] == WAIT_FIRST_S, waits)
        held = sign_in(right, "10.0.0.9", 30 * DAY, T + 1)
        chk("...a try before its wait is over is not judged, the right password's either; another peer is heard meanwhile", held.token is None and held.wait == WAIT_FIRST_S - 1 and sign_in(right, "10.0.0.8", 30 * DAY, T + 1).token, held.wait)
        t, grown = T, []
        for _ in range(8):
            t += (grown[-1] if grown else WAIT_FIRST_S) + 1
            grown.append(sign_in(wrong, "10.0.0.9", 30 * DAY, t).wait)
        chk("...each wrong after doubles it, to a quarter of an hour and no more", grown == [min(WAIT_MOST_S, WAIT_FIRST_S * 2 ** k) for k in range(1, 9)], grown)
        set_password(right)
        for k in range(TOTAL_AN_HOUR):
            sign_in(wrong, "10.0.1.%d" % k, 30 * DAY, T + k)
            if k == ALERT_AT - 2:
                quiet = guessing(T + k)
        d = sign_in(right, "10.0.2.1", 30 * DAY, T + 60)
        chk("TWENTY WRONG IN AN HOUR FROM ANYWHERE CLOSE THE SIGN-IN until the oldest is an hour old; ten are said to the owner", d.token is None and d.wait == HOUR - 60 and quiet == 0 and guessing(T + 60) == TOTAL_AN_HOUR
            and sign_in(right, "10.0.2.1", 30 * DAY, T + HOUR).token and guessing(T + 2 * HOUR) == 0, (d.wait, quiet, guessing(T + 60)))
        e = sign_in(right, "10.0.2.2", 30 * DAY, T + 2 * HOUR)
        close()
        chk("closed: no password, no session, nothing kept", not is_set() and not stands(e.token, T + 2 * HOUR) and not list(home().glob("*.json")))
        heard = {a_: is_peer(a_) for a_ in ("10.1.2.3", "172.16.0.1", "172.31.255.1", "192.168.1.9", "169.254.9.9", "127.0.0.1", "172.32.0.1", "172.15.0.1", "192.169.0.1", "8.8.8.8", "100.64.0.1", "::1", "fe80::1", "::ffff:10.0.0.1", "", "host")}
        chk("heard: a private IPv4 address, and nothing else", [a_ for a_, h in heard.items() if h] == ["10.1.2.3", "172.16.0.1", "172.31.255.1", "192.168.1.9", "169.254.9.9", "127.0.0.1"], heard)

        class H:
            def __init__(self, *lines):
                self.lines = lines

            def get_all(self, name):
                return list(self.lines) if name == "Cookie" else None
        said = cookie("w0rd", 30 * DAY)
        chk("the cookie is this host's alone, over https, out of a script's reach and another site's request, and read back from among others", said.startswith("__Host-") and all(w in said.split("; ") for w in ("Path=/", "Secure", "HttpOnly", "SameSite=Strict", "Max-Age=2592000"))
            and "Domain" not in said and token_of(H("a=1; %s=w0rd; b=2" % COOKIE)) == "w0rd" and token_of(H("x%s=w0rd" % COOKIE)) is None and token_of(H()) is None, said)
        make_certificate({"rig-host", "localhost"}, {ipaddress.ip_address("10.9.8.7"), ipaddress.ip_address("fe80::1")})
        ctx = context()
        ca = ssl.create_default_context(cafile=str(home() / "certificate.pem"))
        seen = ca.get_ca_certs() or [ssl._ssl._test_decode_cert(str(home() / "certificate.pem"))]
        names = sorted(seen[0]["subjectAltName"])
        chk("the certificate is made: this computer's names and addresses in it, TLS 1.2 at least, its key beside it, nothing of its making left", names == [("DNS", "localhost"), ("DNS", "rig-host"), ("IP Address", "10.9.8.7")] and ctx.minimum_version == ssl.TLSVersion.TLSv1_2
            and len(fingerprint().split(":")) == 32 and sorted(p.name for p in home().iterdir() if p.suffix != ".lock") == ["certificate.json", "certificate.pem", "key.pem"], (names, [p.name for p in home().iterdir()]))
        chk("...it serves the names it was made for and not another, and is made anew near its end", certificate_serves({"rig-host"}) and not certificate_serves({"other"}) and not certificate_serves({"rig-host"}, time.time() + CERT_STANDS - CERT_LEFT + DAY))

        def command(words, *typed):
            out, typed = [], list(typed)
            code = _command(words, ask=lambda q: (out.append(q), typed.pop(0))[1], say=out.append)
            return code, "\n".join(out)
        import let_in
        was_asked = let_in.asked
        let_in.asked = lambda port, program: {"kept_out": False, "words": "the rig's firewall lets it in"}
        try:
            code, said = command(["--set-password"], right, right)
            before = said.split("A password of at least")[0]
            chk("THE COMMAND SAYS WHAT IT OPENS BEFORE IT ASKS: what, where, by whom, the firewall's word for that port, and how to shut it; the password is never shown", code == 0 and is_set() and right not in said
                and all(w in before for w in ("https://", "private network", "the rig's firewall lets it in", "--close", "Not your account")) and fingerprint() in said, said.replace(right, "(the password)"))
            at = _read("password.json", None)["id"]
            chk("...two that differ, or an empty one, set nothing", [command(["--set-password"], right, wrong)[0], command(["--set-password"], "")[0]] == [1, 1] and _read("password.json", None)["id"] == at)
            global _openssl
            was_openssl = _openssl

            def none():
                raise ValueError("no openssl is found")
            _openssl = none
            try:
                command(["--set-password"], wrong, wrong)
                missing = None
            except ValueError as ex:
                missing = str(ex)
            finally:
                _openssl = was_openssl
            chk("...with no openssl it says so before it asks, and sets nothing", missing and _read("password.json", None)["id"] == at, missing)
            s1 = sign_in(right, "10.0.0.1", 30 * DAY)
            out_all = command(["--sign-out-all"])
            shut = (stands(s1.token), is_set(), command(["--close"])[0], is_set(), command(["--status"])[1])
            chk("--sign-out-all ends the sessions and keeps the password; --close removes it; --status says it is shut", out_all[0] == 0 and shut[:4] == (False, True, 0, False) and shut[4].startswith("Shut"), shut)
        finally:
            let_in.asked = was_asked
    finally:
        paths.STATE, N = was_state, was_n
    print("ALL PASS" if ok else "FAILURES")
    return ok


if __name__ == "__main__":
    if sys.argv[1:] == ["--selftest"]:
        sys.exit(0 if _selftest() else 1)
    try:
        sys.exit(_command(sys.argv[1:]))
    except ValueError as ex:
        print("Nothing was set: %s" % ex)
        sys.exit(1)
