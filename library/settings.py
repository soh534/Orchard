"""THE MACHINE'S SETTINGS (2026-12-17): what the machine's owner gives the code and no file of the code holds. Each is read one way, here and
nowhere else: the process's own environment first (a child holds what its starter handed down: a release stands in a folder with no .env,
and so does the gate's suite), else the checkout's .env (NAME=value lines). Two kinds only:
  - one with no possible default: the price vendor's key (POLYGON_API_KEY) and the contact the filings service is told who asks
    (SEC_CONTACT); given in neither place it is Missing, an error naming the setting and both places;
  - one with a default, stated once in TABLE beside its name: the address the machine's servers answer on (LISTEN, 127.0.0.1: this
    computer only), the git remote whose code the machine follows and lands (FOLLOW, none: the code changes only when its owner changes
    it), the hours of use the rings keep (RING_HOURS, 0: nothing is kept).
A value given is read by its setting's reader once per process; one that cannot be read is Bad, an error naming the setting and the place
it came from. A value is never printed, in an error or anywhere else.

  NAMES                    every setting
  get(name, root=None)     the value this process uses, read: an address, a remote's name or None, a number of hours, the key's text; or
                           Missing, or Bad
  in_file(env_file, name)  its text in an .env file, or None when the file or the line is not there
  held(env_file)           {name: text} of every NAME=value line the file gives, a setting of this version or not - what the supervisor hands
                           down to the children it starts
  without(environ)         the environment with no setting in it - what a proving instance, a candidate's pass and a rig's bare child get

Run: python settings.py (the rig)."""
import math
import os
import re
import socket
import subprocess
import sys
from pathlib import Path

import env  # noqa: E402,F401                        # where this process stands: where its starter named it, else a session's own (env.stand_as)

ROOT = Path(__file__).resolve().parent.parent
_NO_DEFAULT = object()


class Missing(RuntimeError):
    """A setting with no default neither in the environment nor in the checkout's .env: the work that needs it cannot be done, and says so.
    IT WAITS ON A PERSON (waits_on_person), not on the moment: nothing mends it but a line written where it says - a fact born here, carried
    with the error to the place a person reads it (serve._failure, the refresh's error), never found again in its words."""
    waits_on_person = True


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


def _hours(text, root):
    """A number of hours, zero or more."""
    try:
        h = float(text)
    except ValueError:
        raise ValueError("it is not a number of hours")
    if not math.isfinite(h) or h < 0:
        raise ValueError("it is not a number of hours of zero or more")
    return h


TABLE = {                  # name: (what it is when it is not given, how its words are read, what it is said to a person: what it is and what is so without it - .env.example's lines)
    "POLYGON_API_KEY": (_NO_DEFAULT, _as_given,
                        "The key Orchard asks the price vendor, Polygon.io, with: make one in your account at https://polygon.io/ (its API keys). "
                        "Without it Orchard holds no prices, and its page says so."),
    "SEC_CONTACT": (_NO_DEFAULT, _as_given,
                    "Who asks, as the SEC requires of every program that reads its EDGAR filings: a name and an e-mail address, like "
                    "SEC_CONTACT=Jane Doe jane@example.com. Without it the companies' filings (their fundamentals) are not read."),
    "LISTEN": ("127.0.0.1", _address,
               "The address Orchard's servers answer on: 127.0.0.1 is this computer only; 0.0.0.0 opens the app, with no sign-in, to "
               "everyone on every network this computer is on. Without it, this computer only."),
    "FOLLOW": (None, _remote,
               "The git remote whose code Orchard follows: every minute it fetches it, tests a new commit and runs it. Without it, the "
               "code changes only when you change it."),
    "RING_HOURS": ("0", _hours,
                   "How many hours of the page's use Orchard keeps (what each page showed, a frame at a time, to find a fault after it). "
                   "Without it, nothing is kept."),
}
NAMES = tuple(TABLE)
EXAMPLE = ROOT / ".env.example"
_READ = {}                 # (name, text, root) -> its value: a value is read once per process


_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")


def _lines(env_file):
    """THE FILE'S LINES, ONE READING FOR in_file AND held, so what a process reads and what its starter hands down are one: {name: value or None}
    of every NAME=value line, the first of a name standing, an empty value None. A line is a comment (#), a blank line, or a name and its value
    with spaces around either read as the line it plainly is (LISTEN = 0.0.0.0 is LISTEN); any other line is Bad, naming the file and the line's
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
    default, read, _words = TABLE[name]
    if (os.environ.get(name) or "").strip():
        text, place = os.environ[name].strip(), "this process's environment"
    else:
        text, place = in_file(f, name), str(f)
    if text is None:
        if default is _NO_DEFAULT:
            raise Missing("the setting %s is not given: put %s=... in %s, or in this process's environment" % (name, name, f))
        if default is None:
            return None
        text, place = default, "its default"
    key = (name, text, str(root))
    if key not in _READ:
        try:
            _READ[key] = read(text, root)
        except ValueError as ex:
            raise Bad("the setting %s in %s cannot be read: %s" % (name, place, ex))
    return _READ[key]


def held(env_file):
    """EVERY LINE THE FILE GIVES, NOT ONLY THE NAMES THIS VERSION KNOWS: the starter may be older than what it starts (a landing's release is
    started by the supervisor of the version before it), so a filter by this version's NAMES would keep from a newer release the very setting
    it was made to read. What is handed down is the file whole; the one who reads a setting judges it (get)."""
    return {n: v for n, v in _lines(env_file).items() if v is not None}


def without(environ):
    return {k: v for k, v in environ.items() if k not in NAMES}


def example():
    """THE SETTINGS FILE'S EXAMPLE, WRITTEN FROM TABLE (.env.example, held equal to this by the rig): each setting's words (what it is, what is
    so without it), its default as TABLE holds it (or none possible), and its line - a
    setting's line left empty, which is the setting not given, so a copy read as .env is the machine with nothing given and never pins a default."""
    out = ["# Orchard's settings: copy this file to .env beside it and fill in what you have. Every line is NAME=value; a line starting",
           "# with # is a note. A setting in the environment of the process comes before this file. (Written from library/settings.py.)"]
    for name, (default, _read, words) in TABLE.items():
        out.append("")
        line = ""
        for w in words.split(" "):
            if len(line) + len(w) + 1 > 138:
                out.append("# " + line)
                line = w
            else:
                line = w if not line else line + " " + w
        out.append("# " + line)
        out.append("# No default" if default is _NO_DEFAULT else "# Default: %s" % ("none" if default is None else default))
        out.append("%s=" % name)
    return "\n".join(out) + "\n"


def _selftest():
    import scratch
    fails = []

    def check(what, ok, got=""):
        print(("PASS  " if ok else "FAIL  ") + what, "" if ok else got)
        if not ok:
            fails.append(what)
    check("THE EXAMPLE IS THE TABLE: .env.example is example(), written from TABLE - every setting there with its words, none missing",
          EXAMPLE.exists() and EXAMPLE.read_text(encoding="utf-8") == example() and all(("\n%s=" % n) in example() for n in NAMES),
          "write it again: python -c \"import settings; settings.EXAMPLE.write_text(settings.example(), encoding='utf-8')\" (in library)")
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
        for k_, bad_line in enumerate(("=no-name-zqzq", "no-line-zqzq", "LIS TEN-zqzq=1", "export LISTEN-zqzq=1"), 1):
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
        check("not given, each setting with a default is its default, read: LISTEN this computer only, FOLLOW no remote, RING_HOURS nothing kept",
              (get("LISTEN", root), get("FOLLOW", root), get("RING_HOURS", root)) == ("127.0.0.1", None, 0.0), (get("LISTEN", root), get("FOLLOW", root), get("RING_HOURS", root)))
        (root / ".env").write_text("LISTEN=0.0.0.0\nRING_HOURS=4\n", encoding="utf-8")
        check("given, LISTEN is the address as the system reads it and RING_HOURS a number", (get("LISTEN", root), get("RING_HOURS", root)) == ("0.0.0.0", 4.0), (get("LISTEN", root), get("RING_HOURS", root)))
        (root / ".env").write_text("LISTEN=localhost\n", encoding="utf-8")
        check("LISTEN is read as the system reads the address: a name of this computer is its address", get("LISTEN", root) == "127.0.0.1", get("LISTEN", root))
        refused("LISTEN", "no-such-host-zqzq9.invalid", "not an address this computer can listen on")
        refused("LISTEN", "192.0.2.77", "not an address this computer can listen on")
        nets = []
        try:
            nets = [a for a in socket.gethostbyname_ex(socket.gethostname())[2] if not a.startswith("127.")]
        except OSError:
            pass
        if nets:
            refused("LISTEN", nets[0], "an ask from 127.0.0.1")
        else:
            check("this computer has a network address to try LISTEN on (none found: the check that its asks must arrive is not made)", False)
        for bad_h in ("four", "-1", "nan", "inf"):
            refused("RING_HOURS", bad_h, "hours")
        g = lambda *a: subprocess.run(["git", "-C", str(root), *a], capture_output=True, text=True, timeout=60)
        g("init", "-q")
        g("remote", "add", "upstream", "https://example.invalid/code.git")
        (root / ".env").write_text("FOLLOW=upstream\n", encoding="utf-8")
        check("FOLLOW is a remote the checkout's git holds, by its name", get("FOLLOW", root) == "upstream", get("FOLLOW", root))
        refused("FOLLOW", "origin", "no remote of that name")
        (root / ".env").write_text("LISTEN=0.0.0.0\nFOLLOW=upstream\nRING_HOURS=4\nPATH=x\n", encoding="utf-8")
        check("held: the settings with a default are handed down as given, as the keys are and as any other line is", held(root / ".env") == {"LISTEN": "0.0.0.0", "FOLLOW": "upstream", "RING_HOURS": "4", "PATH": "x"}, held(root / ".env"))
        os.environ["LISTEN"] = "0.0.0.0"
        (root / ".env").write_text("", encoding="utf-8")
        check("a child with no .env reads what its starter handed it: LISTEN from the environment", get("LISTEN", root) == "0.0.0.0", get("LISTEN", root))
        check("without: none of the new settings is left either", without({"LISTEN": "a", "FOLLOW": "b", "RING_HOURS": "c", "PATH": "p"}) == {"PATH": "p"})
    finally:
        for n, v in saved.items():
            os.environ.pop(n, None)
            if v is not None:
                os.environ[n] = v
    print("RESULT:", "ALL PASS" if not fails else "FAILURES: %s" % fails)
    return not fails


if __name__ == "__main__":
    sys.exit(0 if _selftest() else 1)
