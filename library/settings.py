"""THE MACHINE'S SETTINGS: what the person who runs the machine gives the code and no file of the code holds. Each is read one way, here and
nowhere else: the process's own environment first (a child holds what its starter handed down: a release stands in a folder with no .env,
and so does the gate's suite), else the checkout's .env (NAME=value lines). Two kinds only, both in TABLE:
  - ASKED, one with no possible default: only the person can know it, so a newcomer is asked for it (.env.example holds these alone);
    given in neither place it is Missing, an error naming the setting and both places;
  - OPTIONAL, one with a default, stated once in TABLE beside its name: right for a newcomer without an answer, so nobody is asked for it;
    a line of the same .env when given. docs/settings.md describes every setting, the optional ones included.
The names say what the person gets, and none begins with ORCHARD_: that namespace holds a starter's words to its child, read from the
environment alone (env, paths) and never a setting.
A value given is read by its setting's reader once per process; one that cannot be read is Bad, an error naming the setting and the place
it came from. A value is never printed, in an error or anywhere else.

  NAMES                    every setting
  TABLE                    name: Setting(default, read, title, what, without, example) - the one definition every reader below asks
  get(name, root=None)     the value this process uses, read: an address, a remote's name or None, a number of hours, the key's text; or
                           Missing, or Bad
  together(names, what)    settings given together or not at all (a login, keys): every value, or None when none is given, or Missing
  in_file(env_file, name)  its text in an .env file, or None when the file or the line is not there
  held(env_file)           {name: text} of every NAME=value line the file gives, a setting of this version or not - what the supervisor hands
                           down to the children it starts
  without(environ)         the environment with no setting in it - what a proving instance, a candidate's pass and a rig's bare child get
  example(), page()        .env.example (the asked settings) and docs/settings.md (every setting), written from TABLE; the rig holds both files to them

Run: python settings.py (the rig)."""
import math
import os
import re
import socket
import subprocess
import sys
from pathlib import Path
from typing import NamedTuple

import env  # noqa: E402,F401                        # where this process stands: where its starter named it, else a session's own (env.stand_as)

ROOT = Path(__file__).resolve().parent.parent
_NO_DEFAULT = object()


class Missing(RuntimeError):
    """A setting with no default neither in the environment nor in the checkout's .env: the work that needs it cannot be done, and says so.
    IT WAITS ON A PERSON (waits_on_person), not on the moment: nothing mends it but a line written where it says - a fact born here, carried
    with the error to the place a person reads it (serve._failure, the refresh's error), never found again in its words. `names`: the settings
    it is about, as it was born (get, together) - what a person is told is derived from them (told), never from its words; none when what is
    missing is no setting (a key file not in its folder)."""
    waits_on_person = True

    def __init__(self, words, names=()):
        super().__init__(words)
        self.names = tuple(names)


class Bad(RuntimeError):
    """A setting given in words its reader cannot read, or a settings file holding a line that is no setting's: named with the place it came from
    (the file and the line's number), never with its words. It waits on a person, as Missing does."""
    waits_on_person = True


def _as_given(text, root):
    return text


def _address(text, root):
    """THE ADDRESS THE MACHINE'S SERVERS ANSWER ON IS ONE ITS OWN ASKS REACH: every ask the machine makes of its own servers (a landing's door,
    the warm, the probe, the review door, the screen recorder) goes to 127.0.0.1. So the address is tried as a server would use it: a free port
    is listened on there and asked from 127.0.0.1. -> the address as the system reads it (what a listening socket's getsockname says)."""
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        try:
            s.bind((text, 0))
            s.listen(1)
        except OSError as ex:
            raise ValueError("it is not an address this computer can listen on (%s)" % type(ex).__name__)
        s.settimeout(2.0)
        address, port = s.getsockname()
        try:
            c = socket.create_connection(("127.0.0.1", port), timeout=2.0)
        except OSError as ex:
            raise ValueError("this computer listens there, but an ask from 127.0.0.1, where the machine asks its own servers, does not arrive (%s)" % type(ex).__name__)
        try:
            a, _ = s.accept()
            a.close()
        except OSError as ex:
            raise ValueError("an ask from 127.0.0.1 was not taken there (%s)" % type(ex).__name__)
        finally:
            c.close()
        return address
    finally:
        s.close()


def _remote(text, root):
    """A remote the checkout's git holds."""
    r = subprocess.run(["git", "-C", str(root), "remote"], capture_output=True, text=True, timeout=60, encoding="utf-8", errors="replace")
    if r.returncode != 0:
        raise ValueError("git could not list the remotes of %s" % root)
    if text not in r.stdout.split():
        raise ValueError("git holds no remote of that name in %s" % root)
    return text


def _port(text, root):
    """A TCP port a program of this computer may listen on."""
    if not (text.isascii() and text.isdigit() and 1024 <= int(text) <= 65535):
        raise ValueError("it is not a port: a whole number from 1024 to 65535")
    return int(text)


def _days(text, root):
    """A number of days, more than none."""
    try:
        d = float(text)
    except ValueError:
        raise ValueError("it is not a number of days")
    if not math.isfinite(d) or d <= 0:
        raise ValueError("it is not a number of days of more than zero")
    return d


def _hours(text, root):
    """A number of hours, zero or more."""
    try:
        h = float(text)
    except ValueError:
        raise ValueError("it is not a number of hours")
    if not math.isfinite(h) or h < 0:
        raise ValueError("it is not a number of hours of zero or more")
    return h


class Setting(NamedTuple):
    """ONE SETTING, AS EVERY READER ASKS IT: its default (_NO_DEFAULT: none possible, so it is asked), the reader of its words, and what a person
    is told of it - a few words naming what it is (in an error and as the page's heading), what it is, what is so without it, and a line
    that gives it (the page's example)."""
    default: object
    read: object
    title: str
    what: str
    without: str
    example: str

    @property
    def asked(self):
        return self.default is _NO_DEFAULT


TABLE = {
    "POLYGON_API_KEY": Setting(
        _NO_DEFAULT, _as_given, "the key to the price vendor, Polygon.io",
        "The key Orchard asks Polygon.io for prices with. Make one in your account at https://polygon.io/ (under API keys).",
        "Orchard holds no prices, and its page says so.",
        "POLYGON_API_KEY=the-key-from-your-polygon-account"),
    "SEC_CONTACT": Setting(
        _NO_DEFAULT, _as_given, "who asks the SEC for the companies' filings",
        "A name and an e-mail address. The SEC requires every program that reads its EDGAR filings to say who is asking.",
        "the companies' filings (their fundamentals) are not read; the prices and everything made of them are.",
        "SEC_CONTACT=Jane Doe jane@example.com"),
    "APP_ADDRESS": Setting(
        "127.0.0.1", _address, "the address Orchard's pages answer on",
        "The network address the app and the supervisor's status page listen on. 127.0.0.1 is reached only as 127.0.0.1 or localhost. 0.0.0.0 "
        "is every network this computer is on, so this computer can also open Orchard by its own name or network address. Whatever the "
        "address, these pages answer only this computer's own requests; another device signs in at SIGN_IN_PORT.",
        "Orchard is opened at 127.0.0.1 or localhost alone.",
        "APP_ADDRESS=0.0.0.0"),
    "SIGN_IN_PORT": Setting(
        "8443", _port, "the port another device signs in at",
        "The port another device of yours opens Orchard at, over https, after signing in. It is closed until you set a password on this computer.",
        "it is 8443, closed until a password is set.",
        "SIGN_IN_PORT=8443"),
    "SIGN_IN_DAYS": Setting(
        "30", _days, "how long a device stays signed in",
        "How many days a sign-in lasts on a device.",
        "a device signs in again after 30 days.",
        "SIGN_IN_DAYS=30"),
    "UPDATES_FROM": Setting(
        None, _remote, "the git remote Orchard updates itself from",
        "The name of a git remote of this checkout, like origin. Every minute Orchard fetches it, tests the work pushed to its candidate branch "
        "and to branches named queue/..., pushes what passes to its main branch and runs it here, and tests the whole once a night. It pushes, "
        "so it must be a repository you may write to.",
        "Orchard runs this checkout's code as it stands: it changes only when you change it.",
        "UPDATES_FROM=origin"),
    "RECORDING_HOURS": Setting(
        "0", _hours, "how many hours of use Orchard keeps a recording of",
        "A number of hours, like 4 or 1.5. Orchard keeps what each open page showed, a frame at a time, and a video of the browser window "
        "showing Orchard on this computer, so that a fault can be found after it happened; anything older is removed.",
        "nothing is recorded, and no recorder runs.",
        "RECORDING_HOURS=4"),
    "IBKR_PAPER_USERNAME": Setting(
        None, _as_given, "the username of your IBKR paper account",
        "The username you log in to your Interactive Brokers paper trading account with (IBKR's Client Portal, under Settings, Paper Trading "
        "Account). Given with IBKR_PAPER_PASSWORD, it is the paper account's login: the supervisor runs IBKR's Client Portal Gateway on this "
        "computer and logs in to the paper account with it, and the books in the mode ibkr-paper place their orders there. The paper account "
        "trades no real money.",
        "the supervisor runs no gateway; the mode ibkr-paper is greyed where a book is made, saying what is not given, a book already in it says so in the Books pane, and the sim books run.",
        "IBKR_PAPER_USERNAME=your-paper-username"),
    "IBKR_PAPER_PASSWORD": Setting(
        None, _as_given, "the password of your IBKR paper account",
        "The password of the paper account whose username is IBKR_PAPER_USERNAME. The two are given together or not at all.",
        "the supervisor runs no gateway; the mode ibkr-paper is greyed where a book is made, saying what is not given, a book already in it says so in the Books pane, and the sim books run.",
        "IBKR_PAPER_PASSWORD=your-paper-password"),
    "IBKR_LIVE_CONSUMER_KEY": Setting(
        None, _as_given, "the consumer key of your live IBKR account's OAuth keys",
        "Your live Interactive Brokers account's Self-Service OAuth keys are three settings, given together or not at all: this consumer "
        "key, IBKR_LIVE_ACCESS_TOKEN and IBKR_LIVE_ACCESS_TOKEN_SECRET, made on IBKR's Self-Service OAuth page for one of your account's "
        "users, with their key files (dh_prime.txt, private_encryption.pem, private_signature.pem) in .local\\ibkr. With them the Portfolio "
        "pane reads the live account, and a book in the mode ibkr-live places real orders with real money in it. Nothing in Orchard makes "
        "these keys read-only: whether they can trade is decided at IBKR, by the user they are made for.",
        "the Portfolio pane's button is greyed, saying which settings are not given, and a book in the mode ibkr-live cannot trade: the Books pane says the same.",
        "IBKR_LIVE_CONSUMER_KEY=the-consumer-key-from-ibkr"),
    "IBKR_LIVE_ACCESS_TOKEN": Setting(
        None, _as_given, "the access token of your live IBKR account's OAuth keys",
        "The access token IBKR's Self-Service OAuth page gave for IBKR_LIVE_CONSUMER_KEY.",
        "the Portfolio pane's button is greyed, saying which settings are not given, and a book in the mode ibkr-live cannot trade: the Books pane says the same.",
        "IBKR_LIVE_ACCESS_TOKEN=the-access-token-from-ibkr"),
    "IBKR_LIVE_ACCESS_TOKEN_SECRET": Setting(
        None, _as_given, "the access token secret of your live IBKR account's OAuth keys",
        "The access token secret IBKR's Self-Service OAuth page gave with IBKR_LIVE_ACCESS_TOKEN.",
        "the Portfolio pane's button is greyed, saying which settings are not given, and a book in the mode ibkr-live cannot trade: the Books pane says the same.",
        "IBKR_LIVE_ACCESS_TOKEN_SECRET=the-access-token-secret-from-ibkr"),
    "IBKR_LIVE_REALM": Setting(
        "limited_poa", _as_given, "the realm of your live IBKR account's OAuth keys",
        "The realm IBKR's Self-Service OAuth page names for IBKR_LIVE_CONSUMER_KEY. A consumer key made on that page for your own account "
        "has the realm limited_poa.",
        "the realm is limited_poa.",
        "IBKR_LIVE_REALM=limited_poa"),
}
NAMES = tuple(TABLE)
EXAMPLE = ROOT / ".env.example"
PAGE = ROOT / "docs" / "settings.md"
_READ = {}                 # (name, text, root) -> its value: a value is read once per process


_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")


def _lines(env_file):
    """THE FILE'S LINES, ONE READING FOR in_file AND held, so what a process reads and what its starter hands down are one: {name: value or None}
    of every NAME=value line, the first of a name standing, an empty value None. A line is a comment (#), a blank line, or a name and its value
    with spaces around either read as the line it plainly is (APP_ADDRESS = 0.0.0.0 is APP_ADDRESS); any other line is Bad, naming the file and the line's
    number, never its words - a line meant as a setting is never quietly no line, which would leave the machine on a default nobody chose."""
    f = Path(env_file)
    out = {}
    if not f.exists():
        return out
    for k, line in enumerate(f.read_text(encoding="utf-8-sig").splitlines(), 1):
        if not line.strip() or line.strip().startswith("#"):
            continue
        name, eq, value = line.partition("=")
        if not eq or not _NAME.fullmatch(name.strip()):
            raise Bad("the settings file %s holds a line that is not NAME=value, a comment or a blank line: line %d" % (f, k))
        out.setdefault(name.strip(), value.strip() or None)
    return out


def in_file(env_file, name):
    return _lines(env_file).get(name)


def get(name, root=None):
    if name not in NAMES:
        raise ValueError("not a setting: %r (the settings are %s)" % (name, ", ".join(NAMES)))
    root = Path(ROOT if root is None else root)
    f = root / ".env"
    s = TABLE[name]
    if (os.environ.get(name) or "").strip():
        text, place = os.environ[name].strip(), "this process's environment"
    else:
        text, place = in_file(f, name), str(f)
    if text is None:
        if s.asked:
            raise Missing("the setting %s (%s) is not given: put %s=... in %s, or in this process's environment" % (name, s.title, name, f), names=(name,))
        if s.default is None:
            return None
        text, place = s.default, "its default"
    key = (name, text, str(root))
    if key not in _READ:
        try:
            _READ[key] = s.read(text, root)
        except ValueError as ex:
            raise Bad("the setting %s (%s) in %s cannot be read: %s" % (name, s.title, place, ex))
    return _READ[key]


def together(names, what, root=None, needed=False):
    """SETTINGS GIVEN TOGETHER OR NOT AT ALL (a login is a username and its password; keys are a key and its tokens), each an optional setting
    with no default: -> {name: value} when every one is given; None when none is - nothing of what they are for is on this machine - unless
    `needed`, when that is Missing too; Missing when some are given and some are not, naming `what` they are, the ones not given, the ones
    given and where to put a line - names alone, never a value."""
    root = Path(ROOT if root is None else root)
    got = {n: get(n, root) for n in names}
    gone = [n for n in names if got[n] is None]
    if not gone:
        return got
    if len(gone) == len(names) and not needed:
        return None
    given = [n for n in names if got[n] is not None]
    put = "put %s in %s, or in this process's environment" % (" and ".join("%s=..." % n for n in gone), root / ".env")
    if not given:
        raise Missing("%s: not given - %s" % (what, put), names=gone)
    raise Missing("%s: given only in part - %s %s not given (%s %s) - %s" % (
        what, ", ".join(gone), "is" if len(gone) == 1 else "are", ", ".join(given), "is" if len(given) == 1 else "are", put), names=gone)


def machine_file():
    """THE FILE A PERSON GIVES THE MACHINE'S SETTINGS IN: the .env of the machine's checkout (paths.CHECKOUT, the one its data root sits in),
    whose lines the supervisor hands every child it starts - whichever version's folder the process telling it runs from."""
    import paths
    return paths.CHECKOUT / ".env"


def sentence(names, env_file):
    """WHAT A PERSON IS TOLD OF SETTINGS NOT GIVEN, ONE SENTENCE FROM TABLE for any number of them: each by its title and its name, the file
    to put them in and each one's example line, and the step after it. Names and TABLE's words alone - never a value."""
    s = [TABLE[n] for n in names]
    one = len(s) == 1
    return "Orchard needs %s, which %s not given: add the line%s %s to the file %s, with your own value%s, and start Orchard again." % (
        " and ".join("%s (%s)" % (x.title, n) for n, x in zip(names, s)), "is" if one else "are", "" if one else "s",
        " and ".join(x.example for x in s), env_file, "" if one else "s")


def told(e):
    """A FAILURE THAT WAITS ON A PERSON (Missing, Bad), AS THAT PERSON IS TOLD IT: a Missing about settings is the sentence of its names
    (sentence, naming machine_file); any other in its own words, which were written for that person (a file's line that is no setting's,
    a key file not in its folder)."""
    if isinstance(e, Missing) and e.names:
        return sentence(e.names, machine_file())
    return str(e)


def held(env_file):
    """EVERY LINE THE FILE GIVES, NOT ONLY THE NAMES THIS VERSION KNOWS: the starter may be older than what it starts (a landing's release is
    started by the supervisor of the version before it), so a filter by this version's NAMES would keep from a newer release the very setting
    it was made to read. What is handed down is the file whole; the one who reads a setting judges it (get)."""
    return {n: v for n, v in _lines(env_file).items() if v is not None}


def without(environ):
    return {k: v for k, v in environ.items() if k not in NAMES}


def _wrapped(words, width=136):
    """Words as lines of at most width characters, broken at spaces."""
    out, line = [], ""
    for w in words.split(" "):
        if line and len(line) + len(w) + 1 > width:
            out.append(line)
            line = w
        else:
            line = w if not line else line + " " + w
    return out + [line]


def example():
    """THE SETTINGS FILE'S EXAMPLE, WRITTEN FROM TABLE (.env.example, held equal to this by the rig): the asked settings alone - those with no
    default, which only the person can know - each with what it is, what is so without it, an example and its line left empty (the setting not
    given, so a copy read as .env is the machine with nothing given). A setting with a default is not asked: the header says that there are
    such settings and where they are described (page), so the file a newcomer fills in holds only what only they can give."""
    out = ["# " + x for x in _wrapped(
        "Orchard's settings. Copy this file to .env beside it and fill in the lines below: only you can know them. Orchard has optional "
        "settings too, each already right without an answer; docs/settings.md describes them, and one is given by adding its NAME=value line "
        "to the same .env. Every line is NAME=value; a line starting with # is a note. A setting in the environment of the process comes "
        "before this file. (Written from library/settings.py.)")]
    for name, s in TABLE.items():
        if not s.asked:
            continue
        out.append("")
        out += ["# " + x for x in _wrapped("%s Without it, %s For example: %s" % (s.what, s.without, s.example))]
        out.append("%s=" % name)
    return "\n".join(out) + "\n"


def page():
    """THE SETTINGS' PAGE, WRITTEN FROM TABLE (docs/settings.md, held equal to this by the rig): every setting, the asked ones first, each with
    what it is, what is so without it, its default and an example line - for a person who has never seen Orchard."""
    out = ["# Orchard's settings", "",
           "Orchard reads its settings from a file named `.env` in its folder: one `NAME=value` per line, and a line starting with `#` is a note. "
           "A setting given in the environment of the process comes before the file. To begin, copy `.env.example` to `.env` and fill in its lines.",
           "", "*Written from `library/settings.py`: a setting is changed there, and this page is written again from it.*"]
    for asked, head, said in ((True, "Asked: only you can know these", "`.env.example` holds these. None has a default: without one, the work that needs it stops and says so."),
                              (False, "Optional: each is already right without an answer", "To choose something else, add the setting's line to the same `.env`.")):
        out += ["", "## " + head, "", said]
        for name, s in TABLE.items():
            if s.asked != asked:
                continue
            out += ["", "### %s: %s" % (name, s.title), "", s.what, "",
                    "- Without it, %s" % s.without, "- Default: %s" % ("none possible" if s.asked else "none" if s.default is None else "`%s`" % s.default),
                    "- Example: `%s`" % s.example]
    return "\n".join(out) + "\n"


def _selftest():
    import scratch
    fails = []

    def check(what, ok, got=""):
        print(("PASS  " if ok else "FAIL  ") + what, "" if ok else got)
        if not ok:
            fails.append(what)
    again = "write both again: python -c \"import settings; settings.EXAMPLE.write_text(settings.example(), encoding='utf-8'); settings.PAGE.write_text(settings.page(), encoding='utf-8')\" (in library)"
    ex_text = EXAMPLE.read_text(encoding="utf-8") if EXAMPLE.exists() else ""
    page_text = PAGE.read_text(encoding="utf-8") if PAGE.exists() else ""
    asked_ = [n for n, s in TABLE.items() if s.asked]
    check("THE EXAMPLE IS THE TABLE: .env.example is example(), written from TABLE", ex_text == example(), again)
    check("...and it asks exactly the settings with no default, each by an empty line of its own; a setting with a default stands in it nowhere, and its header points to the page",
          [ln[:-1] for ln in ex_text.splitlines() if ln.endswith("=") and not ln.startswith("#")] == asked_ and not any(n in ex_text for n in NAMES if n not in asked_)
          and "docs/settings.md" in ex_text and "optional" in ex_text, ex_text)
    check("THE PAGE IS THE TABLE: docs/settings.md is page(), written from TABLE", page_text == page(), again)
    heads = [ln[4:].split(":")[0] for ln in page_text.splitlines() if ln.startswith("### ")]
    check("...and it describes every setting and no other, the asked ones first, each with what it is, what is so without it, its default and an example",
          heads == asked_ + [n for n in NAMES if n not in asked_]
          and all(s.what in page_text and ("Without it, " + s.without) in page_text and ("`%s`" % s.example) in page_text for s in TABLE.values())
          and page_text.count("- Default: ") == len(NAMES), heads)
    check("NO SETTING'S NAME BEGINS WITH ORCHARD_: that namespace is a starter's words to its child, which the supervisor hands no child from the file",
          not [n for n in NAMES if n.upper().startswith("ORCHARD_")], [n for n in NAMES if n.upper().startswith("ORCHARD_")])
    check("...and the address's words say what is true of every address: only this computer's own requests are answered there, and another device signs in at the port of its own (library/asker.py)",
          "SIGN_IN_PORT" in TABLE["APP_ADDRESS"].what and "only this computer's own requests" in TABLE["APP_ADDRESS"].what and "another device" in TABLE["APP_ADDRESS"].what
          and "everyone" not in TABLE["APP_ADDRESS"].what)
    saved = {n: os.environ.pop(n, None) for n in NAMES}
    try:
        root = Path(scratch.folder(prefix="settings-rig-"))

        def words_of(said):
            """A message's own words: the place it names taken out, so a value looked for is never found in the scratch folder's random name."""
            return said.replace(str(root), "")
        try:
            get("SEC_CONTACT", root)
            check("a setting in neither place is Missing", False, "no error")
        except Missing as e:
            check("a setting in neither place is Missing, naming the setting and both places", "SEC_CONTACT" in str(e) and str(root / ".env") in str(e) and "environment" in str(e), str(e))
            check("...and it waits on a person, as Bad does: the fact is born with the error, never read from its words",
                  getattr(e, "waits_on_person", None) is True and getattr(Bad("x"), "waits_on_person", None) is True and getattr(RuntimeError("x"), "waits_on_person", None) is None)
            check("...and it names the setting it is about, as it was born", e.names == ("SEC_CONTACT",), e.names)
            told_ = told(e)
            check("TOLD: a Missing about a setting is one sentence from TABLE - its title and its name, the machine's .env, its example line and the step after it - none of the error's words",
                  told_ == sentence(("SEC_CONTACT",), machine_file()) and TABLE["SEC_CONTACT"].title in told_ and "(SEC_CONTACT)" in told_ and str(machine_file()) in told_
                  and TABLE["SEC_CONTACT"].example in told_ and told_.endswith("start Orchard again.") and "this process's environment" not in told_ and told_.count(". ") == 0, told_)
        two_ = sentence(("POLYGON_API_KEY", "SEC_CONTACT"), Path("X.env"))
        check("...one rule for any number: two not given are one sentence naming both, the file once",
              two_ == "Orchard needs %s (POLYGON_API_KEY) and %s (SEC_CONTACT), which are not given: add the lines %s and %s to the file X.env, with your own values, and start Orchard again."
              % (TABLE["POLYGON_API_KEY"].title, TABLE["SEC_CONTACT"].title, TABLE["POLYGON_API_KEY"].example, TABLE["SEC_CONTACT"].example), two_)
        check("...and a failure that waits on a person but names no setting is told in its own words (a key file not in its folder, a line that is no setting's)",
              told(Missing("a key file is not in its folder")) == "a key file is not in its folder" and told(Bad("the settings file f holds a line that is not NAME=value: line 2")).endswith("line 2"))
        (root / ".env").write_text("POLYGON_API_KEY=k-file\nSEC_CONTACT=\nOTHER=x\n", encoding="utf-8")
        check("the checkout's .env is read when the environment holds nothing", get("POLYGON_API_KEY", root) == "k-file")
        try:
            get("SEC_CONTACT", root)
            check("an empty line is not a value", False, "no error")
        except Missing:
            check("an empty line is not a value: Missing", True)
        os.environ["POLYGON_API_KEY"] = " k-env "
        check("the process's environment comes first", get("POLYGON_API_KEY", root) == "k-env")
        check("held: every line the file gives with a value, a setting this version knows or not", held(root / ".env") == {"POLYGON_API_KEY": "k-file", "OTHER": "x"}, held(root / ".env"))
        (root / "lines.env").write_bytes("\ufeff# A=comment\n\n  # B=comment\nNEWER = 0.0.0.0\n  SPACED=  x y  \nEMPTY=\nNEWER=second\n".encode("utf-8"))
        check("held: a comment and a blank line are no lines, an empty value none; spaces around a name or its value are the line it plainly is (NEWER = 0.0.0.0 is NEWER); a name's first line stands; in_file reads them as held does",
              held(root / "lines.env") == {"NEWER": "0.0.0.0", "SPACED": "x y"} and in_file(root / "lines.env", "NEWER") == "0.0.0.0" and in_file(root / "lines.env", "EMPTY") is None, held(root / "lines.env"))
        for k_, bad_line in enumerate(("=no-name-zqzq", "no-line-zqzq", "APP ADDRESS-zqzq=1", "export APP_ADDRESS-zqzq=1"), 1):
            (root / "bad.env").write_text("# a comment\n\nOK=1\n%s\n" % bad_line, encoding="utf-8")
            said_ = []
            for read_ in (lambda: held(root / "bad.env"), lambda: in_file(root / "bad.env", "OK")):
                try:
                    said_.append("read: %r" % (read_(),))
                except Bad as e:
                    said_.append(str(e))
            check("a line that is not NAME=value, a comment or a blank line is refused by held and in_file alike, naming the file and its line's number, never its words (%d)" % k_,
                  all(str(root / "bad.env") in x and "line 4" in x and "zqzq" not in words_of(x) for x in said_), said_)
        check("held: no file = nothing", held(root / "none.env") == {})
        check("without: no setting is left, everything else is", without({"POLYGON_API_KEY": "a", "SEC_CONTACT": "b", "PATH": "p"}) == {"PATH": "p"})
        try:
            get("PATH", root)
            check("only a setting is read here", False, "no error")
        except ValueError:
            check("only a setting is read here: another name is refused", True)
        del os.environ["POLYGON_API_KEY"]

        def refused(name, text, words):
            """The setting given as `text` in the checkout's .env is Bad, naming the setting, its place and why, never the value."""
            (root / ".env").write_text("%s=%s\n" % (name, text), encoding="utf-8")
            try:
                got = get(name, root)
                check("%s given unreadable words is Bad (%s)" % (name, words), False, "read as a value: %r" % (got,))
            except Bad as e:
                check("%s given unreadable words is Bad, naming the setting and its place and saying %s, never the value" % (name, words),
                      name in str(e) and str(root / ".env") in str(e) and words in str(e) and text not in words_of(str(e)), str(e))
        (root / ".env").write_text("", encoding="utf-8")
        check("not given, each setting with a default is its default, read: APP_ADDRESS this computer only, UPDATES_FROM no remote, RECORDING_HOURS nothing kept",
              (get("APP_ADDRESS", root), get("UPDATES_FROM", root), get("RECORDING_HOURS", root)) == ("127.0.0.1", None, 0.0), (get("APP_ADDRESS", root), get("UPDATES_FROM", root), get("RECORDING_HOURS", root)))
        (root / ".env").write_text("APP_ADDRESS=0.0.0.0\nRECORDING_HOURS=4\n", encoding="utf-8")
        check("given, APP_ADDRESS is the address as the system reads it and RECORDING_HOURS a number", (get("APP_ADDRESS", root), get("RECORDING_HOURS", root)) == ("0.0.0.0", 4.0), (get("APP_ADDRESS", root), get("RECORDING_HOURS", root)))
        (root / ".env").write_text("APP_ADDRESS=localhost\n", encoding="utf-8")
        check("APP_ADDRESS is read as the system reads the address: a name of this computer is its address", get("APP_ADDRESS", root) == "127.0.0.1", get("APP_ADDRESS", root))
        refused("APP_ADDRESS", "no-such-host-zqzq9.invalid", "not an address this computer can listen on")
        refused("APP_ADDRESS", "192.0.2.77", "not an address this computer can listen on")
        nets = []
        try:
            nets = [a for a in socket.gethostbyname_ex(socket.gethostname())[2] if not a.startswith("127.")]
        except OSError:
            pass
        if nets:
            refused("APP_ADDRESS", nets[0], "an ask from 127.0.0.1")
        else:
            check("this computer has a network address to try APP_ADDRESS on (none found: the check that its asks must arrive is not made)", False)
        for bad_h in ("four", "-1", "nan", "inf"):
            refused("RECORDING_HOURS", bad_h, "hours")
        g = lambda *a: subprocess.run(["git", "-C", str(root), *a], capture_output=True, text=True, timeout=60)
        g("init", "-q")
        g("remote", "add", "upstream", "https://example.invalid/code.git")
        (root / ".env").write_text("UPDATES_FROM=upstream\n", encoding="utf-8")
        check("UPDATES_FROM is a remote the checkout's git holds, by its name", get("UPDATES_FROM", root) == "upstream", get("UPDATES_FROM", root))
        refused("UPDATES_FROM", "origin", "no remote of that name")
        (root / ".env").write_text("APP_ADDRESS=0.0.0.0\nUPDATES_FROM=upstream\nRECORDING_HOURS=4\nPATH=x\n", encoding="utf-8")
        check("held: the settings with a default are handed down as given, as the keys are and as any other line is", held(root / ".env") == {"APP_ADDRESS": "0.0.0.0", "UPDATES_FROM": "upstream", "RECORDING_HOURS": "4", "PATH": "x"}, held(root / ".env"))
        os.environ["APP_ADDRESS"] = "0.0.0.0"
        (root / ".env").write_text("", encoding="utf-8")
        check("a child with no .env reads what its starter handed it: APP_ADDRESS from the environment", get("APP_ADDRESS", root) == "0.0.0.0", get("APP_ADDRESS", root))
        check("without: none of the new settings is left either", without({"APP_ADDRESS": "a", "UPDATES_FROM": "b", "RECORDING_HOURS": "c", "PATH": "p"}) == {"PATH": "p"})
        del os.environ["APP_ADDRESS"]
        import brokers
        check("SETTINGS GIVEN TOGETHER: every name of the broker's groups is a setting with no default (given or not, never a value chosen for the person)",
              all(n in TABLE and TABLE[n].default is None for n in brokers.PAPER_LOGIN + brokers.LIVE_KEYS), [n for n in brokers.PAPER_LOGIN + brokers.LIVE_KEYS if n not in TABLE or TABLE[n].default is not None])
        planted = {"IBKR_PAPER_USERNAME": "rig-user-zq91", "IBKR_PAPER_PASSWORD": "rig-pass-zq92"}
        (root / ".env").write_text("POLYGON_API_KEY=k\n", encoding="utf-8")
        none_ = together(brokers.PAPER_LOGIN, "the login", root)
        said_t = []
        try:
            together(brokers.PAPER_LOGIN, "the login", root, needed=True)
        except Missing as e:
            said_t.append(str(e))
        (root / ".env").write_text("IBKR_PAPER_USERNAME=%s\n" % planted["IBKR_PAPER_USERNAME"], encoding="utf-8")
        try:
            together(brokers.PAPER_LOGIN, "the login", root)
        except Missing as e:
            said_t.append(str(e))
        os.environ["IBKR_PAPER_PASSWORD"] = planted["IBKR_PAPER_PASSWORD"]
        whole_ = together(brokers.PAPER_LOGIN, "the login", root)
        del os.environ["IBKR_PAPER_PASSWORD"]
        check("...none given is None (nothing of it on this machine), or Missing when needed, naming every one and the .env",
              none_ is None and len(said_t) == 2 and said_t[0].startswith("the login: not given - put IBKR_PAPER_USERNAME=... and IBKR_PAPER_PASSWORD=... in " + str(root / ".env")), said_t[:1])
        check("...given in part is Missing, naming the one not given and the one given", said_t[1].startswith("the login: given only in part - IBKR_PAPER_PASSWORD is not given (IBKR_PAPER_USERNAME is)"), said_t[1:])
        check("...given whole (one line in the file, one in the environment) is every value", whole_ == planted, sorted(whole_ or {}))
        check("...and no planted value is in any word it said", not [w for w in said_t if any(v in words_of(w) for v in planted.values())])
    finally:
        for n, v in saved.items():
            os.environ.pop(n, None)
            if v is not None:
                os.environ[n] = v
    print("RESULT:", "ALL PASS" if not fails else "FAILURES: %s" % fails)
    return not fails


if __name__ == "__main__":
    sys.exit(0 if _selftest() else 1)
