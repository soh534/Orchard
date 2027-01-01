"""WHO ASKS (2026-12-19; the servers hold the keys of a real brokerage account, and nothing decided who may call them): whether a request is
this computer's own is ONE fact of the request, decided once, where it enters - every server's handler (app/serve.py's: the app, every
release, a proving and a suite server, a compute child; app/supervisor.py's status server) mixes in Own before its http.server
handler, so a request the rule refuses is answered 403 before any route sees it. Every server but one answers this computer alone; that one,
the sign-in's listener (app/serve.py), answers another device of the owner's, and is there only while a password is set (library/sign_in.py).

WHO ASKS IS A WORD EVERY REQUEST CARRIES, from the door it came through to the method that answers it: OWN (this computer), SIGNED_IN (a
device of the owner's), STRANGER (anyone else), the widest first. It is derived at the door (carried), never handed in:
  THE LISTENER says who a request through it is at most (Listener.asker), and whether it reads a hop's words (Listener.hops). Each server's
    class states its own; one that states none answers nothing. One that asks for a sign-in (Listener.session) makes a request whose session does
    not stand a STRANGER's. It says as well what it speaks (Listener.scheme) and whom it hears (Listener.peer): the rule below reads both.
  A HOP - a server of this Orchard asking another on a request's behalf: a compute child, another release - is marked HOP and says for whom
    (FOR). Its word can only narrow: the asker is the narrowest of the listener's and every word given. A hop that says no word, or one that
    is no asker, is refused. A listener that reads no hop's words deletes them from the request first, so a client's own copy says nothing.
  THE ROUTE states who it answers (Own.askers, each server's); any other asker is refused here, before the route.
  THE ANSWER TO A HOP says the asker it was judged as (FOR again): the one who sent it relays the reply only where the two agree (heard). A
    release older than this fact says nothing, so what it answers is relayed to this computer alone.

THE RULE (refused, in this order; the first that holds is the refusal):
  1. THE PEER IS ONE THE LISTENER HEARS, and unless it says otherwise that is this machine alone: the connection's own peer address (the
     socket's, never a header) is a loopback address or one of this machine's addresses. A local ask through the host name arrives from the machine's network address, not 127.0.0.1 (seen 2026-12-19).
  2. THE HOST IS THIS MACHINE'S: the Host header names this machine - localhost, a loopback address, its host name (any case, with and
     without its DNS suffix) or one of its addresses - at the port the connection came to (a page of another name pointed at this machine,
     DNS rebinding, is refused here).
  3. NO OTHER SITE SPEAKS THROUGH THE BROWSER: an Origin header is this server's own origin (what the listener speaks, a name of rule 2, the port the connection
     came to); "null" is no origin of this server's. A Sec-Fetch-Site other than same-origin or none (the person's own typing, a bookmark) is
     refused, save a top-level navigation - GET, Sec-Fetch-Mode navigate, Sec-Fetch-Dest document: a link on another site that opens the page
     shows the page to the person and nothing to the site (it cannot read a navigation's reply), and no GET changes anything (the rig).
     A request carrying neither header (curl, the probe, the trader, the suite's asks, the recorder) is judged by rules 1 and 2 alone.
THIS MACHINE is derived at the moment from the machine itself: its host name and canonical name (getaddrinfo, AI_CANONNAME) and every
address its host name resolves to on the machine (its interfaces), and the address the connection arrived at - never a list written by
hand. Every reply also carries X-Frame-Options: DENY and Cross-Origin-Resource-Policy: same-origin (no other site frames a page of it or
embeds a reply of it). A refusal is said once: 403, a short plain text, never the request's own words, and one line in the server's log per
peer and rule every SAID_EVERY_S.

  carried(listener, headers) -> the asker, or Refused      the word a request comes in with
  hop(who, sent, machine=False) -> {header: value}         the words one hop says
  heard(who, headers) -> bool                              whether the reply to a hop was given to the one it was asked for
  judged(peer, here, method, headers, machine_now=None, listener=PLAIN) -> None (it passes) or Refused(rule, words)
  machine(here=None) -> Machine(names, addresses)         this computer at the moment
  is_this_machine(address, here=None, mach=None)          a loopback address or one of this machine's
  Own                                                    the handler mixin: the door at parse_request, the headers at end_headers

Run: python asker.py --selftest                           the rule as a table of cases, and the log said once"""
import ipaddress
import socket
import sys
import threading
import time
from collections import namedtuple
from urllib.parse import urlsplit

import env  # noqa: E402,F401                        # where this process stands: where its starter named it, else a session's own (env.stand_as)

SAID_EVERY_S = 300                                     # a refusal's line in the log: at most one per (peer, rule) in this long, so a scanner cannot fill the log
NOT_HERE = "this address answers only the computer Orchard runs on"
OWN, SIGNED_IN, STRANGER = "own", "signed-in", "stranger"
ASKERS = (OWN, SIGNED_IN, STRANGER)                    # the widest first: what a later one may ask, an earlier one may too
THIS_COMPUTER = frozenset({OWN})                       # who a route answers, as it states it: this computer alone ...
A_DEVICE_TOO = frozenset({OWN, SIGNED_IN})             # ... or a signed-in device as well
A_DEVICE = frozenset({SIGNED_IN})                      # ... or a signed-in device alone: how it leaves
A_STRANGER = frozenset({STRANGER})                     # ... or one that has not signed in alone: how it comes in
WHO_ANSWERED = (THIS_COMPUTER, A_DEVICE_TOO, A_DEVICE, A_STRANGER)
FOR, HOP, MACHINE = "X-Orchard-For", "X-Ask-Sent", "X-Orchard-Machine"   # a hop's words: for whom, the moment it was sent, and that the machine asks rather than a person
# a server's own statement: who a request through it is at most; whether it reads a hop's words; what it speaks; whom it hears (peer(address), None: this
# machine alone); and whether a request's session stands (session(headers), None: it asks for none)
Listener = namedtuple("Listener", "asker hops scheme peer session", defaults=("http", None, None))
DEFAULT_PORT = {"http": 80, "https": 443}
PLAIN = Listener(OWN, True)                            # a listener only this computer's own requests pass (judged): its programs', and its servers' hops
Refused = namedtuple("Refused", "rule words")
Machine = namedtuple("Machine", "names addresses")
REFUSALS = {
    "peer": Refused("peer", NOT_HERE),
    "host": Refused("host", "this Orchard answers only by this computer's own names, at the port it was asked at"),
    "origin": Refused("origin", "another site's page cannot ask this Orchard"),
    "site": Refused("site", "another site's page cannot ask this Orchard (a link may open its page, and nothing else)"),
    "hop": Refused("hop", "a request passed on inside this Orchard must say for whom it asks"),
    "route": Refused("route", "this is answered only on the computer Orchard runs on"),
}


def narrowest(askers):
    """The asker of `askers` who may ask the least."""
    return max(askers, key=ASKERS.index)


def carried(listener, headers):
    """WHO A REQUEST IS FROM: the narrowest of the listener's asker, a stranger where its session does not stand, and every word it carries (FOR,
    however many times it is given) - or the refusal of a hop that says no word, or a word that is no asker."""
    words = headers.get_all(FOR) or []
    if (headers.get(HOP) is not None and not words) or any(w not in ASKERS for w in words):
        return REFUSALS["hop"]
    signed = listener.session is None or listener.session(headers)
    return narrowest([listener.asker, *([] if signed else [STRANGER]), *words])


def hop(who, sent, machine=False):
    """THE WORDS OF ONE HOP made for `who` at the moment `sent` (epoch seconds), and whether the machine asks rather than a person."""
    return dict({HOP: repr(sent), FOR: who}, **({MACHINE: "1"} if machine else {}))


def heard(who, headers):
    """THE REPLY TO A HOP MAY BE RELAYED to `who`: it was given to that asker, as the one who answered says; to this computer whatever it says."""
    return who == OWN or headers.get(FOR) == who


def _address(text):
    """An address as the system reads it - its brackets and zone gone, an IPv4 address carried in IPv6 unwrapped - or None for a name."""
    t = str(text or "").strip()
    if t.startswith("[") and t.endswith("]"):
        t = t[1:-1]
    t = t.split("%", 1)[0]
    try:
        a = ipaddress.ip_address(t)
    except ValueError:
        return None
    if a.version == 6 and a.ipv4_mapped is not None:
        a = a.ipv4_mapped
    return a


def machine(here=None):
    """THIS COMPUTER AT THE MOMENT: its names - localhost, its host name and its canonical name (with its DNS suffix when it has one), each
    also without the suffix, in lower case - and its addresses: every address its host name resolves to on the machine (its interfaces, IPv4
    and IPv6) and `here`, the address a connection arrived at (the machine's by construction). Loopback is judged by the address itself."""
    host = socket.gethostname()
    names, addresses = {"localhost", host.lower()}, set()
    try:
        for fam, _t, _p, canon, sa in socket.getaddrinfo(host, None, 0, 0, 0, socket.AI_CANONNAME):
            if canon:
                names.add(canon.lower().rstrip("."))
            a = _address(sa[0])
            if a is not None:
                addresses.add(a)
    except OSError:
        pass
    names |= {n.split(".", 1)[0] for n in names}
    a = _address(here)
    if a is not None:
        addresses.add(a)
    return Machine(frozenset(names), frozenset(addresses))


def is_this_machine(address, here=None, mach=None):
    """An address of this computer: a loopback address, or one of its own (machine). A name is no address."""
    a = _address(address)
    if a is None:
        return False
    if a.is_loopback:
        return True
    return a in (mach or machine(here)).addresses


def _names_this_machine(name, mach):
    """A host as a URL names it (no port) names this computer: localhost, a loopback address, one of its names or addresses."""
    a = _address(name)
    if a is not None:
        return a.is_loopback or a in mach.addresses
    n = str(name or "").strip().lower().rstrip(".")
    return n != "" and n in mach.names


def _host_port(text, default):
    """A Host header as (name, port): the port as written, or `default` (the scheme's own) when none is; None when it cannot be read."""
    t = str(text or "").strip()
    if not t:
        return None
    if t.startswith("["):
        end = t.find("]")
        if end < 0:
            return None
        name, rest = t[:end + 1], t[end + 1:]
        if rest and not rest.startswith(":"):
            return None
        port = rest[1:] if rest else ""
    elif t.count(":") == 1:
        name, port = t.split(":")
    elif ":" in t:
        return None
    else:
        name, port = t, ""
    if port == "":
        return name, default
    if not port.isdigit():
        return None
    return name, int(port)


def judged(peer, here, method, headers, machine_now=None, listener=PLAIN):
    """THE ONE JUDGMENT of whether a request is heard at a listener: peer the connection's peer address, here (address, port) the connection's own end, method the request's,
    headers its headers (anything with .get). -> None when it is, else the Refused of the first rule that holds.
    machine_now: this computer as a rig gives it; else derived at the moment, and only when an address or a name is not plainly loopback."""
    here_address, here_port = here[0], int(here[1])
    seen = {}

    def mach():
        if "m" not in seen:
            seen["m"] = machine_now if machine_now is not None else machine(here_address)
        return seen["m"]
    p = _address(peer)
    if p is None or not (listener.peer(str(p)) if listener.peer is not None else p.is_loopback or p in mach().addresses):
        return REFUSALS["peer"]
    hp = _host_port(headers.get("Host"), DEFAULT_PORT[listener.scheme])
    if hp is None or hp[1] != here_port or not _names_this_machine(hp[0], mach()):
        return REFUSALS["host"]
    origin = headers.get("Origin")
    if origin is not None:
        try:
            o = urlsplit(origin.strip())
            o_port = o.port if o.port is not None else DEFAULT_PORT[listener.scheme]
        except ValueError:
            return REFUSALS["origin"]
        if o.scheme != listener.scheme or o.path not in ("", "/") or o.query or o.username is not None or o_port != here_port or not _names_this_machine(o.hostname, mach()):
            return REFUSALS["origin"]
    site = headers.get("Sec-Fetch-Site")
    if site is not None and site.strip().lower() not in ("same-origin", "none"):
        navigation = method == "GET" and (headers.get("Sec-Fetch-Mode") or "").strip().lower() == "navigate" and (headers.get("Sec-Fetch-Dest") or "").strip().lower() == "document"
        if not navigation:
            return REFUSALS["site"]
    return None


_SAID = {}                                             # (peer, rule) -> [the moment its line was last said, the refusals not said since]
_SAID_LOCK = threading.Lock()


def said_once(peer, rule, now=None):
    """Whether a refusal of `peer` by `rule` is said now, and how many were not said since the last: -> (say, unsaid)."""
    now = time.time() if now is None else now
    with _SAID_LOCK:
        if len(_SAID) > 4096:                          # a scanner of many addresses: what has had its say long ago is forgotten
            for k in [k for k, v in _SAID.items() if now - v[0] >= SAID_EVERY_S]:
                del _SAID[k]
        got = _SAID.get((peer, rule))
        if got is not None and now - got[0] < SAID_EVERY_S:
            got[1] += 1
            return False, 0
        unsaid = got[1] if got is not None else 0
        _SAID[(peer, rule)] = [now, 0]
        return True, unsaid


class Own:
    """THE DOOR EVERY REQUEST OF A SERVER PASSES (mixed in before an http.server handler): parse_request reads the request line and the
    headers, then judges who asks - a refusal is answered here (403, plain words, the connection closed) and parse_request says False, so
    the request reaches no route: no do_GET, no do_POST, no static file, no HEAD or OPTIONS. Every reply - a page, a JSON answer, an error,
    a file, a refusal - carries the headers that keep it out of another site's frame and page. A handler says a refusal's line where its
    server's log is (refusal_said), and who each of its routes answers (askers). Past the door, self.asker is who asks."""

    def parse_request(self):
        self.asker = None
        if not super().parse_request():
            return False
        listener = self.server.listener
        if not listener.hops:
            for h in (FOR, HOP, MACHINE):
                del self.headers[h]
        got = judged(self.client_address[0], self.connection.getsockname()[:2], self.command, self.headers, listener=listener)
        if got is None:
            who = carried(listener, self.headers)
            if isinstance(who, Refused):
                got = who
            else:
                self.asker = who
                if who not in self.askers():
                    got = REFUSALS["route"]
        if got is None:
            return True
        self._refuse(got)
        return False

    def askers(self):
        """WHO THE ROUTE OF THIS REQUEST ANSWERS (self.command, self.path), each server's to state: none stated, none answered."""
        raise NotImplementedError("%s states no askers of its routes" % type(self).__name__)

    def _refuse(self, got):
        self._refusal(got)
        peer = self.client_address[0]
        say, unsaid = said_once(peer, got.rule)
        if say:
            self.refusal_said("refused %s %r from %s by the %s rule: %s%s" % (self.command, (self.path or "")[:120], peer, got.rule, got.words,
                                                                               " (%d more refused since its last line)" % unsaid if unsaid else ""))

    def _refusal(self, got):
        """A refusal's reply."""
        body = ("refused: %s\n" % got.words).encode("utf-8")
        self.close_connection = True                   # the request's body, if any, is never read as a next request
        self.send_response(403)
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Connection", "close")
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def send_error(self, code, message=None, explain=None):
        """The server's own error page (a malformed request, a file not there) in its code's standard words alone: never the request's own text
        written back as HTML (http.server puts a bad request line or path in its page)."""
        super().send_error(code)

    def refusal_said(self, line):
        sys.stderr.write("%s [asker] %s\n" % (time.strftime("%Y-%m-%d %H:%M:%S"), line))
        sys.stderr.flush()

    def end_headers(self):
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Cross-Origin-Resource-Policy", "same-origin")
        if getattr(self, "asker", None) is not None and self.headers.get(HOP) is not None:
            self.send_header(FOR, self.asker)
        super().end_headers()


def _selftest():
    fails = []

    def check(name, ok, got=None):
        print(("  ok   " if ok else "  FAIL ") + name + ("" if ok else "  got: %r" % (got,)))
        if not ok:
            fails.append(name)
    lan, lan6, wsl = "192.168.200.4", "2001:db8::2", "172.31.200.1"
    m = Machine(frozenset({"localhost", "the-desktop", "the-desktop.home.example"}),
                frozenset({ipaddress.ip_address(lan), ipaddress.ip_address(lan6), ipaddress.ip_address(wsl)}))
    here = ("127.0.0.1", 8770)
    here_lan = (lan, 8770)

    def ask(peer, at, method="GET", **h):
        return judged(peer, at, method, {k.replace("_", "-"): v for k, v in h.items()}, machine_now=m)

    def rule(got):
        return None if got is None else got.rule
    # what each kind of asker sends, as it sends it
    page_get = dict(Host="localhost:8770", Sec_Fetch_Site="same-origin", Sec_Fetch_Mode="cors", Sec_Fetch_Dest="empty")
    page_post = dict(page_get, Origin="http://localhost:8770")
    cases = [
        ("the machine's own program at 127.0.0.1 (urllib: Host 127.0.0.1:port, no Origin, no Sec-Fetch)", ask("127.0.0.1", here, Host="127.0.0.1:8770"), None),
        ("the machine's own program through localhost", ask("127.0.0.1", here, Host="localhost:8770"), None),
        ("an ask over IPv6 loopback", ask("::1", ("::1", 8770), Host="[::1]:8770"), None),
        ("an IPv4 peer carried in IPv6 (a dual-stack socket)", ask("::ffff:127.0.0.1", here, Host="127.0.0.1:8770"), None),
        ("the owner's browser through the host name: it arrives from the machine's network address", ask(lan, here_lan, Host="the-desktop:8770", Sec_Fetch_Site="none", Sec_Fetch_Mode="navigate", Sec_Fetch_Dest="document"), None),
        ("the host name with its DNS suffix and a trailing dot", ask(lan, here_lan, Host="the-desktop.home.example.:8770"), None),
        ("the machine's network address named as the host", ask(lan, here_lan, Host="192.168.200.4:8770"), None),
        ("the machine's IPv6 address named as the host, with a zone", ask(lan6, (lan6, 8770), Host="[2001:db8::2%12]:8770"), None),
        ("the page's own read (fetch, same-origin)", ask("127.0.0.1", here, **page_get), None),
        ("the page's own write (POST, Origin its own)", ask("127.0.0.1", here, "POST", **page_post), None),
        ("the page's own write through the host name", ask(lan, here_lan, "POST", Host="the-desktop:8770", Origin="http://the-desktop:8770", Sec_Fetch_Site="same-origin", Sec_Fetch_Mode="cors", Sec_Fetch_Dest="empty"), None),
        ("a page opened from localhost writing to the host name (same machine, same port)", ask(lan, here_lan, "POST", Host="the-desktop:8770", Origin="http://localhost:8770"), None),
        ("the person typing the address (Sec-Fetch-Site none)", ask("127.0.0.1", here, Host="localhost:8770", Sec_Fetch_Site="none", Sec_Fetch_Mode="navigate", Sec_Fetch_Dest="document"), None),
        ("A TOP-LEVEL NAVIGATION from another site (a link that opens the page) passes", ask("127.0.0.1", here, Host="localhost:8770", Sec_Fetch_Site="cross-site", Sec_Fetch_Mode="navigate", Sec_Fetch_Dest="document", Sec_Fetch_User="?1"), None),
        ("another device on the network", ask("192.168.200.1", here_lan, Host="192.168.200.4:8770"), "peer"),
        ("another device naming the machine by its host name", ask("192.168.200.1", here_lan, Host="the-desktop:8770"), "peer"),
        ("another device's IPv6 address", ask("2001:db8::1", (lan6, 8770), Host="[2001:db8::2]:8770"), "peer"),
        ("a virtual machine beside it (its address is not the machine's own)", ask("172.31.200.2", (wsl, 8770), Host="172.31.200.1:8770"), "peer"),
        ("a peer that is no address", ask("", here, Host="localhost:8770"), "peer"),
        ("a header claiming the ask was forwarded from loopback changes nothing", ask("192.168.200.1", here_lan, Host="localhost:8770", X_Forwarded_For="127.0.0.1", X_Orchard_Forwarded="1"), "peer"),
        ("DNS REBINDING: a local peer whose Host is another site's name", ask("127.0.0.1", here, Host="evil.example:8770"), "host"),
        ("a Host naming this machine at another port", ask("127.0.0.1", here, Host="localhost:8700"), "host"),
        ("a Host with no port (http's 80, not this server's)", ask("127.0.0.1", here, Host="localhost"), "host"),
        ("no Host at all", ask("127.0.0.1", here), "host"),
        ("a Host that cannot be read", ask("127.0.0.1", here, Host="localhost:87x0"), "host"),
        ("a Host of another address", ask("127.0.0.1", here, Host="10.200.0.3:8770"), "host"),
        ("a Host that only begins like localhost", ask("127.0.0.1", here, Host="localhost.evil.example:8770"), "host"),
        ("CROSS-SITE WRITE: a POST with another site's Origin", ask("127.0.0.1", here, "POST", Host="localhost:8770", Origin="https://evil.example"), "origin"),
        ("a POST with Origin null (a sandboxed frame, a file page)", ask("127.0.0.1", here, "POST", Host="localhost:8770", Origin="null"), "origin"),
        ("a POST from this machine's other port (another server's page, same site)", ask("127.0.0.1", here, "POST", Host="localhost:8770", Origin="http://localhost:8700"), "origin"),
        ("a POST whose Origin is https", ask("127.0.0.1", here, "POST", Host="localhost:8770", Origin="https://localhost:8770"), "origin"),
        ("a GET with another site's Origin (a cross-origin fetch)", ask("127.0.0.1", here, Host="localhost:8770", Origin="http://evil.example"), "origin"),
        ("a cross-site POST navigation (a form on another site) - Origin and Sec-Fetch both say so", ask("127.0.0.1", here, "POST", Host="localhost:8770", Origin="https://evil.example", Sec_Fetch_Site="cross-site", Sec_Fetch_Mode="navigate", Sec_Fetch_Dest="document"), "origin"),
        ("a cross-site POST that carries no Origin but says cross-site", ask("127.0.0.1", here, "POST", Host="localhost:8770", Sec_Fetch_Site="cross-site", Sec_Fetch_Mode="no-cors", Sec_Fetch_Dest="empty"), "site"),
        ("an image tag on another site (GET, no-cors, image)", ask("127.0.0.1", here, Host="localhost:8770", Sec_Fetch_Site="cross-site", Sec_Fetch_Mode="no-cors", Sec_Fetch_Dest="image"), "site"),
        ("another site's frame of the page (navigate, iframe)", ask("127.0.0.1", here, Host="localhost:8770", Sec_Fetch_Site="cross-site", Sec_Fetch_Mode="navigate", Sec_Fetch_Dest="iframe"), "site"),
        ("a same-site page of another port (localhost:8700's page asking :8770)", ask("127.0.0.1", here, Host="localhost:8770", Sec_Fetch_Site="same-site", Sec_Fetch_Mode="cors", Sec_Fetch_Dest="empty"), "site"),
        ("a POST navigation from another site with no Origin is still no navigation that passes (GET only)", ask("127.0.0.1", here, "POST", Host="localhost:8770", Sec_Fetch_Site="cross-site", Sec_Fetch_Mode="navigate", Sec_Fetch_Dest="document"), "site"),
        ("a HEAD navigation from another site (GET only)", ask("127.0.0.1", here, "HEAD", Host="localhost:8770", Sec_Fetch_Site="cross-site", Sec_Fetch_Mode="navigate", Sec_Fetch_Dest="document"), "site"),
    ]
    for name, got, want in cases:
        check("%s -> %s" % (name, want or "passes"), rule(got) == want, got)
    # THE LISTENER ANOTHER DEVICE SIGNS IN AT: https, hearing the addresses it says; the same rule
    door, at = Listener(SIGNED_IN, False, "https", lambda a: a.startswith("192.168."), lambda h: h.get("Cookie") == "stands"), (lan, 8443)

    def far(peer, method="GET", **h):
        return judged(peer, at, method, {k.replace("_", "-"): v for k, v in h.items()}, machine_now=m, listener=door)
    own_post = dict(Host="the-desktop:8443", Origin="https://the-desktop:8443", Sec_Fetch_Site="same-origin", Sec_Fetch_Mode="cors", Sec_Fetch_Dest="empty")
    for name, got, want in [
        ("a device beside it, its address typed", far("192.168.200.1", Host="the-desktop:8443", Sec_Fetch_Site="none", Sec_Fetch_Mode="navigate", Sec_Fetch_Dest="document"), None),
        ("a device beside it, its page's own write over https", far("192.168.200.1", "POST", **own_post), None),
        ("an address the listener does not hear, whatever it names", far("203.0.113.9", "POST", **own_post), "peer"),
        ("this listener's port over http as the Origin", far("192.168.200.1", "POST", **dict(own_post, Origin="http://the-desktop:8443")), "origin"),
        ("another site's page in the device's browser", far("192.168.200.1", "POST", **dict(own_post, Origin="https://evil.example")), "origin"),
        ("another site's name pointed at this computer", far("192.168.200.1", Host="evil.example:8443"), "host"),
        ("a Host with no port is https's 443, not this listener's", far("192.168.200.1", Host="the-desktop"), "host"),
        ("the plain pages' port as the host", far("192.168.200.1", Host="the-desktop:8770"), "host"),
    ]:
        check("at the sign-in's listener: %s -> %s" % (name, want or "passes"), rule(got) == want, got)
    from email.message import Message

    def said(listener, *words):
        h = Message()
        for k, v in words:
            h[k] = v
        got = carried(listener, h)
        return rule(got) if isinstance(got, Refused) else got
    sent = (HOP, "1.0")
    for what, got, want in [
        ("no word at a plain listener: its own asker", said(PLAIN), OWN),
        ("a hop for a device", said(PLAIN, sent, (FOR, SIGNED_IN)), SIGNED_IN),
        ("a hop for a stranger", said(PLAIN, sent, (FOR, STRANGER)), STRANGER),
        ("A WORD NARROWS AND NEVER WIDENS: a device's listener told 'own'", said(Listener(SIGNED_IN, True), sent, (FOR, OWN)), SIGNED_IN),
        ("...a stranger's listener told 'signed-in'", said(Listener(STRANGER, True), (FOR, SIGNED_IN)), STRANGER),
        ("...two words: the narrower, in either order", (said(PLAIN, sent, (FOR, OWN), (FOR, SIGNED_IN)), said(PLAIN, sent, (FOR, SIGNED_IN), (FOR, OWN))), (SIGNED_IN, SIGNED_IN)),
        ("A SESSION THAT STANDS is a signed-in device, one that does not, or none, is a stranger - never this computer", (said(door, ("Cookie", "stands")), said(door, ("Cookie", "x")), said(door)), (SIGNED_IN, STRANGER, STRANGER)),
        ("A HOP THAT SAYS NO WORD is refused", said(PLAIN, sent), "hop"),
        ("...and one whose word is no asker, or empty", (said(PLAIN, sent, (FOR, "admin")), said(PLAIN, (FOR, "")), said(PLAIN, sent, (FOR, OWN), (FOR, "x"))), ("hop",) * 3),
        ("the reply to a hop is relayed where it was given to the one it was asked for; an older release's, which says no one, to this computer alone",
         (heard(OWN, {}), heard(SIGNED_IN, {}), heard(SIGNED_IN, {FOR: SIGNED_IN}), heard(SIGNED_IN, {FOR: OWN}), heard(STRANGER, {FOR: SIGNED_IN})), (True, False, True, False, False)),
    ]:
        check("%s -> %s" % (what, want), got == want, got)
    live = machine("127.0.0.1")
    host = socket.gethostname().lower()
    check("THIS MACHINE AT THE MOMENT holds localhost and its host name, and an address beside loopback", "localhost" in live.names and host in live.names and len(live.addresses - {ipaddress.ip_address("127.0.0.1")}) > 0, live)
    check("...and a peer at one of its addresses is this machine's, another is not", all(is_this_machine(str(a), mach=live) for a in live.addresses) and not is_this_machine("192.0.2.77", mach=live) and is_this_machine("127.0.0.5") and is_this_machine("::1"), live)
    check("a refusal's words never hold the request's own text", all("evil" not in r.words for r in REFUSALS.values()))
    _SAID.clear()
    seq = [said_once("10.200.0.1", "peer", now=1000.0), said_once("10.200.0.1", "peer", now=1001.0), said_once("10.200.0.1", "peer", now=1002.0),
           said_once("10.200.0.1", "host", now=1003.0), said_once("10.200.0.2", "peer", now=1004.0), said_once("10.200.0.1", "peer", now=1000.0 + SAID_EVERY_S)]
    check("A REFUSAL IS SAID ONCE: one line per peer and rule in SAID_EVERY_S, the next naming how many were not said",
          seq == [(True, 0), (False, 0), (False, 0), (True, 0), (True, 0), (True, 2)], seq)
    _SAID.clear()
    print("RESULT:", "ALL PASS" if not fails else "FAIL: " + ", ".join(fails))
    return not fails


if __name__ == "__main__":
    if sys.argv[1:] != ["--selftest"]:
        raise SystemExit("library/asker.py: --selftest (the rule's table)")
    sys.exit(0 if _selftest() else 1)
