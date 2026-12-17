"""THE PUBLIC PART GIVES NOTHING AWAY (2026-12-17: the product's code may be published, and what is public once may be copied for good).
The public part is every file of the product's code (paths.CODE_FOLDERS), the checkout's settings for the editor (.claude/settings.json),
its README, the settings' example and page and the lists its starter installs, that git holds or would take (a new file not yet added is read too: what is published is what is committed, and the rig runs
before the commit); this rig reads each whole, as text, and fails on a shape that would give the machine's owner away:

  AN ADDRESS   an e-mail address, unless at a name kept for examples (RFC 2606 and 6761: example.com, .net, .org, and the names under
               .example, .test, .invalid, .localhost) - a contact the code needs is the machine's setting (library/settings.py)
  AN ACCOUNT   a number shaped as a broker's account (U, DU or DF, a letter or none, then digits) other than the one the rigs invent
  A FOLDER     an absolute path into a machine's folders: a drive's, a user's home, a drive as Git's shell spells it - an example
               names a folder relative to the checkout, and a system folder is asked of the system (gateway.java_exe: ProgramFiles)

It holds no private value itself, and never prints what it found, only where and which shape: a public file cannot carry the list of
what is private, so it reads shapes, never names. Not the tripwire: that one counts marks of the code against a list that shrinks, in
the code alone (its reads() is the size hook's too); this reads every text the part holds, and its list is empty for good.

  python app/public_rig.py     the rig on made-up texts, then the scan (the gate's command)"""
import re
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "library"))
import env  # noqa: E402,F401                        # where this process stands: where its starter named it, else a session's own (env.stand_as)
import paths  # noqa: E402

ROOT = HERE.parent
PUBLIC = paths.CODE_FOLDERS + (".claude/settings.json", "README.md", ".env.example", "docs/settings.md", ".python-version", "requirements.txt", "constraints.txt")
INVENTED_ACCOUNT = "DU1234567"                        # the paper account the broker's rig invents (library/brokers/ibkr.py)
_EXAMPLE = re.compile(r"(?:^|\.)(?:example\.(?:com|net|org)|example|test|invalid|localhost)$", re.I)
_ADDRESS = re.compile(r"[\w.+-]+@((?:[A-Za-z0-9-]+\.)+[A-Za-z]{2,})(?![\w-])")
_ACCOUNT = re.compile(r"(?<![\w])(?:U|DU|DF)[A-Z]?\d{6,8}(?![\w])")
_FOLDER = re.compile(r"(?<![\w])[A-Z]:(?:\\\\|\\|/)+[A-Za-z0-9_][\w.-]"         # a drive's: C:\x, D:/x, E:\\x as a string spells it
                     r"|(?<![\w.~/])/(?:home|Users)/[\w.-]"                     # a user's home
                     r"|(?<![\w.~/])/[a-z]/[A-Za-z][\w.-]+/")                   # a drive as Git's shell spells it: a slash, its letter, a slash, a folder


def held():
    """{path: text} of every file of the public part git holds or would take: held, or new and not ignored."""
    names = subprocess.run(["git", "ls-files", "--cached", "--others", "--exclude-standard", "--"] + list(PUBLIC), cwd=str(ROOT), capture_output=True, text=True, check=True).stdout.splitlines()
    return {n: (ROOT / n).read_text(encoding="utf-8", errors="replace") for n in sorted(names) if (ROOT / n).is_file()}


def found(texts):
    """[(path, line, shape)] of every shape found in {path: text}: an address, an account, a folder."""
    out = []
    for rel, t in texts.items():
        at = lambda m: t.count("\n", 0, m.start()) + 1
        out += [(rel, at(m), "an address") for m in _ADDRESS.finditer(t) if not _EXAMPLE.search(m.group(1))]
        out += [(rel, at(m), "an account") for m in _ACCOUNT.finditer(t) if m.group(0) != INVENTED_ACCOUNT]
        out += [(rel, at(m), "a folder") for m in _FOLDER.finditer(t)]
    return sorted(out)


def _selftest():
    fails = []

    def check(what, ok, got=""):
        print(("PASS  " if ok else "FAIL  ") + what, "" if ok else got)
        if not ok:
            fails.append(what)
    at = "@"                                          # every made-up value is put together here, so this file holds none of the shapes it reads
    bad = {"an address": ["ua = 'Orchard someone" + at + "mail.com'", "to: a.b+c" + at + "sub.mail.co.uk"],
           "an account": ['["U" + "7654321"]'.replace('" + "', ""), "DU" + "T123456", "DF" + "1234567", "U" + "12345678"],
           "a folder": ["C" + ":\\Users\\someone\\x", "E" + ":/Code/x", '"E' + ':\\\\Code\\\\x"', "cd /c" + "/" + "Users/x", "/home" + "/someone", "/Users" + "/someone", "/e" + "/Code/x"]}
    good = ["contact" + at + "example.com", "git" + at + "example.org:x/y.git", "a" + at + "host.test", "DU" + "1234567", "as L:\\n    while", r"/\w:\d/.test(x)",
            "https://www.sec.gov/Archives/edgar/data/1", "..\\orchard\\.venv", "../orchard/app", "s.replace(/a/g, b)", "x = 123456789", "id U1234", "HTTP://x"]
    for shape, texts in bad.items():
        for i, t in enumerate(texts):
            got = found({"f": t})
            check("%s is found (case %d)" % (shape, i + 1), [s for _f, _l, s in got] == [shape], got)
    check("what is not one of the shapes is not found: an example's address, the invented account, an escape, a regex, a link, a relative folder, a long number",
          found({"f%d" % i: t for i, t in enumerate(good)}) == [], found({"f%d" % i: t for i, t in enumerate(good)}))
    check("where, not what: a finding names the file and the line", found({"a/b.py": "x\n\ny = 'U" + "7654321'"}) == [("a/b.py", 3, "an account")])
    return not fails


def main():
    if not _selftest():
        print("RESULT: FAILURES in the rig")
        return 1
    texts = held()
    got = found(texts)
    for rel, ln, shape in got:
        print("FOUND  %s:%d  %s" % (rel, ln, shape))
    print("RESULT:", "ALL PASS - %d files of the public part read, nothing found" % len(texts) if not got else "FAILURES: %d found in the public part (above)" % len(got))
    return 0 if not got else 1


if __name__ == "__main__":
    sys.exit(main())
