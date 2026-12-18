"""THE PUBLIC PART GIVES NOTHING AWAY (2026-12-17: the product's code may be published, and what is public once may be copied for good).
The public part is every file of the product's code (paths.CODE_FOLDERS), the checkout's settings for the editor (.claude/settings.json),
its README and install manual, the settings' example and page and the lists its starter installs, that git holds or would take (a new file not yet added is read too: what is published is what is committed, and the rig runs
before the commit); this rig reads each whole, as text, and fails on a shape that would give the machine's owner away:

  AN ADDRESS   an e-mail address, unless at a name kept for examples (RFC 2606 and 6761: example.com, .net, .org, and the names under
               .example, .test, .invalid, .localhost) - a contact the code needs is the machine's setting (library/settings.py)
  AN ACCOUNT   a number shaped as a broker's account (U, DU or DF, a letter or none, then digits) other than the one the rigs invent
  A FOLDER     an absolute path into a machine's folders: a drive's, a user's home, a drive as Git's shell spells it - an example
               names a folder relative to the checkout, and a system folder is asked of the system (gateway.java_exe: ProgramFiles)
  A PERSON     a comment or a text that names or quotes the program's owner or another worker, by a pronoun or by a worker's
               name (_PERSON): a comment states its reason, never who asked. A key is a text too: a thing is named as what it
               is, never by whose it is, so a pronoun in quotes is found as one in words. A name in code is named the same way: a
               word of code is split into its parts (snake_case and camelCase alike) and a part that is a pronoun is found - a .py
               file's code is its names (the tokenizer's), any other file's every word. The folders in OWED are not yet
               rewritten: their lines are counted, not failed, and the count may only fall (OWED_MOST)

It holds no private value itself, and never prints what it found, only where and which shape: a public file cannot carry the list of
what is private, so it reads shapes, never names. Not the tripwire: that one counts marks of the code against a list that shrinks, in
the code alone (its reads() is the size hook's too); this reads every text the part holds, and its list is empty for good.

  python app/public_rig.py     the rig on made-up texts, then the scan (the gate's command)"""
import io
import re
import subprocess
import tokenize
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "library"))
import env  # noqa: E402,F401                        # where this process stands: where its starter named it, else a session's own (env.stand_as)
import paths  # noqa: E402

ROOT = HERE.parent
PUBLIC = paths.CODE_FOLDERS + (".claude/settings.json", "README.md", "docs/install.md", ".env.example", "docs/settings.md", ".python-version", "requirements.txt", "constraints.txt")
INVENTED_ACCOUNT = "DU1234567"                        # the paper account the broker's rig invents (library/brokers/ibkr.py)
_EXAMPLE = re.compile(r"(?:^|\.)(?:example\.(?:com|net|org)|example|test|invalid|localhost)$", re.I)
_ADDRESS = re.compile(r"[\w.+-]+@((?:[A-Za-z0-9-]+\.)+[A-Za-z]{2,})(?![\w-])")
_ACCOUNT = re.compile(r"(?<![\w])(?:U|DU|DF)[A-Z]?\d{6,8}(?![\w])")
_FOLDER = re.compile(r"(?<![\w])[A-Z]:(?:\\\\|\\|/)+[A-Za-z0-9_][\w.-]"         # a drive's: C:\x, D:/x, E:\\x as a string spells it
                     r"|(?<![\w.~/])/(?:home|Users)/[\w.-]"                     # a user's home
                     r"|(?<![\w.~/])/[a-z]/[A-Za-z][\w.-]+/")                   # a drive as Git's shell spells it: a slash, its letter, a slash, a folder
_PRONOUN = "(?:%s)" % "|".join("h" + w for w in ("is", "im", "imself", "e"))   # put together, so this file names no one
_PERSON = re.compile((r"(?<!\w)%s(?!\w)" % _PRONOUN)   # a pronoun, at a text's ends and as a key in quotes too; not part of a word
                     + r"|\btalk session\b|\bthe researcher\b|\bthe watcher\b|\blaptop's Claude\b|\bFable review\b", re.I)   # the workers by their names
OWED = ("prototyping", "lab", "docs", ".claude/hooks")   # THE PLACES NOT YET REWRITTEN (a person in them is counted, not failed): each part of the work empties one
OWED_MOST = 707                                       # the lines a person is named on in OWED, at most: lowered as each part lands, never raised


def held(part=PUBLIC):
    """{path: text} of every file of `part` (the public part) git holds or would take: held, or new and not ignored."""
    names = subprocess.run(["git", "ls-files", "--cached", "--others", "--exclude-standard", "--"] + list(part), cwd=str(ROOT), capture_output=True, text=True, check=True).stdout.splitlines()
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


def _prose(rel, t):
    """[(line, text)] of what a file says in words: a .py file's comments and strings (a name in code is code), any other file whole."""
    if not rel.endswith(".py"):
        return [(1, t)]
    out = []
    try:
        for tok in tokenize.generate_tokens(io.StringIO(t).readline):
            if tok.type in (tokenize.COMMENT, tokenize.STRING) or tok.type == getattr(tokenize, "FSTRING_MIDDLE", -1):
                out.append((tok.start[0], tok.string))
    except (tokenize.TokenError, SyntaxError, IndentationError):
        return [(1, t)]
    return out


_WORD = re.compile(r"[A-Za-z_$][\w$]*")               # a word of code: a name in Python, JS and HTML alike
_PART = re.compile(r"[A-Z]+(?![a-z])|[A-Z]?[a-z]+")    # a word's parts: snake_case's between its underscores, camelCase's at each capital (an acronym one part)
_PRONOUN_PART = re.compile(_PRONOUN + "$", re.I)


def _code_words(rel, t):
    """[(line, word)] of the words of a file's code: a .py file's names (the tokenizer's), any other file's every word."""
    if rel.endswith(".py"):
        try:
            return [(tok.start[0], tok.string) for tok in tokenize.generate_tokens(io.StringIO(t).readline) if tok.type == tokenize.NAME]
        except (tokenize.TokenError, SyntaxError, IndentationError):
            pass
    return [(ln, m.group(0)) for ln, s in enumerate(t.split("\n"), 1) for m in _WORD.finditer(s)]


def names_a_person(word):
    """Is a part of a word of code a pronoun (_PRONOUN): a whole part, never letters inside one."""
    return any(_PRONOUN_PART.match(p) for p in _PART.findall(word))


def persons(texts):
    """[(path, line)] of every line of {path: text} that names or quotes a person (_PERSON) or holds a word of code that does (names_a_person), each line once."""
    out = set()
    for rel, t in texts.items():
        for ln, s in _prose(rel, t):
            out |= {(rel, ln + s.count("\n", 0, m.start())) for m in _PERSON.finditer(s)}
        out |= {(rel, ln) for ln, w in _code_words(rel, t) if names_a_person(w)}
    return sorted(out)


def owed(rel):
    return any(rel == o or rel.startswith(o + "/") for o in OWED)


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
    h = "h" + "is"                                    # put together here too, so this file names no one
    planted = ["x = 1   # %s call: sums, not means" % h, 'def f():\n    """As h' + 'e said, the open."""', "# the talk " + "session's item 11", "e = 'the research" + "er: 16.7 s'",
               "# %s 2026-10-08 design" % h.upper(), "y = 2\n# the watch" + "er's trace",
               'chk("normal once it answers h' + 'im", ok)', "raise ValueError('%s page offers no menu')" % h,
               "x = store['%s']" % h, '"""{"%s": what the file holds}"""' % h, 'notify = {"%s": []}' % h]
    for i, t in enumerate(planted):
        check("a person named in a comment, a text or a key in quotes is found (case %d)" % (i + 1), len(persons({"f.py": t})) == 1, persons({"f.py": t}))
    e_ = "h" + "e"
    named = {"f.py": ["def %s_page_opens():\n    return 1" % h, "def f(a, %s_p):\n    return a" % h, "%s, b = 1, 2" % e_, "x.%s_bytes = 2" % h, "r_%s = f()" % h, "n%s = 3" % h.upper()],
             "f.js": ["const %sPage = 1;" % h, "let x%s = f(y);" % e_.title(), "function open%sView(a) {}" % h.title()],
             "f.html": ['<button onclick="show%sRuns()">' % h.title()]}
    for rel, ts in named.items():
        for i, t in enumerate(ts):
            check("a name in code whose part is a pronoun is found: a def, a parameter, a variable, an attribute, camelCase in JS and HTML (%s case %d)" % (rel, i + 1),
                  persons({rel: t}) == [(rel, 1)], persons({rel: t}))
    honest = ["# this history: the theme, then the checks", "x = store['the%s']" % h, '"""{"%sto": what the file holds}"""' % h, 'raise ValueError("unreadable rule spec")',
              'print("the shell", "where")', "# saved_lines_%s.json" % h,
              "these, other, cache, where, helper, she, theirs = 1, 2, 3, 4, 5, 6, 7", "self.history_p, ahead_s = HTTPHeader, hesitate", "def thereHelper(heading, %sto): pass" % h]
    check("what names no one is not found: a word inside a word, in a key too, an error's words, a name whose parts are words of their own",
          persons({"f%d.py" % i: t for i, t in enumerate(honest)}) == [], persons({"f%d.py" % i: t for i, t in enumerate(honest)}))
    honest_js = {"f.js": "const theseHelpers = otherCache.where; let historyOf = sheTheirs, aHeading = HTTPHeader;", "f.html": '<div class="the-header" onclick="this.hesitate()">'}
    check("...in JS and HTML too: camelCase parts that are words of their own", persons(honest_js) == [], persons(honest_js))
    check("a file not of Python is read whole", persons({"a.md": "x\nas h" + "e asked"}) == [("a.md", 2)])
    check("where: a person found names the file and the line, in a docstring's second line too", persons({"a/b.py": 'def f():\n    """x\n    %s word"""' % h}) == [("a/b.py", 3)])
    return not fails


def main():
    if not _selftest():
        print("RESULT: FAILURES in the rig")
        return 1
    texts = held()
    got = found(texts)
    named = persons(dict(texts, **held(OWED)))
    got += [(rel, ln, "a person") for rel, ln in named if not owed(rel)]
    still = [(rel, ln) for rel, ln in named if owed(rel)]
    for rel, ln, shape in sorted(got):
        print("FOUND  %s:%d  %s" % (rel, ln, shape))
    print("OWED   %d lines name a person in the folders not yet rewritten (%s), at most %d" % (len(still), ", ".join(OWED), OWED_MOST))
    if len(still) > OWED_MOST:
        got.append(("", 0, "more owed lines than OWED_MOST"))
        print("FOUND  the owed lines rose: %d > %d" % (len(still), OWED_MOST))
    print("RESULT:", "ALL PASS - %d files of the public part read, nothing found" % len(texts) if not got else "FAILURES: %d found in the public part (above)" % len(got))
    return 0 if not got else 1


if __name__ == "__main__":
    sys.exit(main())
