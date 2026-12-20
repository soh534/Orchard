"""THE PUBLIC PART GIVES NOTHING AWAY (2026-12-17: the product's code may be published, and what is public once may be copied for good).
The public part is every file of the product's code (paths.CODE_FOLDERS),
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
               file's code is its names (the tokenizer's), any other file's every word
  THE GUARDS   the editor's guards' folder (.claude/hooks) put on the import path or read by the product's code (app/, library/): a
               statement of a .py file's code whose string literals name it - ".claude" beside "hooks", or a path holding both - and
               that puts a path on sys.path, imports, opens or reads (guards_reached). The product needs nothing of the guards; the one
               line that names the folder is its definition in the setup's list (paths.SETUP), which reaches
               nothing. A docstring and a comment are words, not code. The edge: a path kept in a name on one statement and reached on
               another is not seen
  THE SETUP    a file git holds that is the setup (paths.SETUP: the instructions, the editor's settings and guards, the design
               log - an installation's own, never the product's) or lies under one of its folders (setup_tracked): ignored by
               .gitignore, so only a forced add brings one back, and this finds it

It holds no private value itself, and never prints what it found, only where and which shape: a public file cannot carry the list of
what is private, so it reads shapes, never names. Not the tripwire: that one counts marks of the code against a list that shrinks, in
the code alone (its reads() is the size hook's too); this reads every text the part holds, and its list is empty for good.

  python app/public_rig.py     the rig on made-up texts, then the scan (the gate's command)"""
import ast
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
PUBLIC = paths.CODE_FOLDERS + ("README.md", "docs/install.md", ".env.example", "docs/settings.md", ".python-version", "requirements.txt", "constraints.txt")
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


def listed(part=()):
    """[path] of every file of `part` (the whole checkout when empty) git holds or would take: held, or new and not ignored."""
    return subprocess.run(["git", "ls-files", "--cached", "--others", "--exclude-standard", "--"] + list(part), cwd=str(ROOT), capture_output=True, text=True, check=True).stdout.splitlines()


def held(part=PUBLIC):
    """{path: text} of every file of `part` (the public part) git holds or would take (listed)."""
    return {n: (ROOT / n).read_text(encoding="utf-8", errors="replace") for n in sorted(listed(part)) if (ROOT / n).is_file()}


def setup_tracked(names):
    """[path] of every path of `names` that is an entry of the setup (paths.SETUP) or lies under one."""
    return sorted(n for n in names if any(n == e or n.startswith(e + "/") for e in paths.SETUP))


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


_GUARDS = re.compile(r"\.claude[\\/]+hooks|^hooks$")          # the guards' folder in a literal, whole or as the last part a path is joined from
_REACH = {"open", "read_text", "read_bytes", "import_module", "spec_from_file_location", "run_path", "exec_module", "__import__", "exec", "load_source"}   # a statement's names that read or import


def _statements(t):
    """[(line, [the value of each string literal of the code], {the names})] of each statement of a .py file's code, by the tokenizer: a
    statement's own line is its first; a string that begins a statement (a docstring) and a comment are words, not code."""
    out, lits, names, first, start = [], [], set(), None, True
    try:
        for tok in tokenize.generate_tokens(io.StringIO(t).readline):
            if tok.type in (tokenize.NEWLINE, tokenize.ENDMARKER):
                if first is not None:
                    out.append((first, lits, names))
                lits, names, first, start = [], set(), None, True
                continue
            if tok.type in (tokenize.NL, tokenize.COMMENT, tokenize.INDENT, tokenize.DEDENT):
                continue
            if first is None:
                first = tok.start[0]
            if tok.type == tokenize.STRING and not start:
                try:
                    lits.append(str(ast.literal_eval(tok.string)))
                except (ValueError, SyntaxError):
                    lits.append(tok.string)
            elif tok.type == tokenize.NAME:
                names.add(tok.string)
            start = False
    except (tokenize.TokenError, SyntaxError, IndentationError):
        return []
    return out


def guards_reached(texts):
    """[(path, line)] of every statement of the code of {path: text} that names the guards' folder in its literals (".claude" beside "hooks",
    or a path holding both) and puts a path on the import path, imports, opens or reads."""
    out = []
    for rel, t in texts.items():
        if not rel.endswith(".py"):
            continue
        for ln, lits, names in _statements(t):
            if any(_GUARDS.search(v) for v in lits) and any(".claude" in v for v in lits) and ({"sys", "path"} <= names or names & _REACH):
                out.append((rel, ln))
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
    c_ = "." + "claude"                               # put together here too, so this file's code names the guards' folder on no line
    put = [('sys.path.insert(0, str(ROOT / "%s" / "hooks"))' % c_, 1), ('import sys\nsys.path.append("%s/hooks")' % c_, 2),
           ('x = 1\nf = (ROOT / "%s" / "hooks" / "a.py").read_text()' % c_, 2), ('sys.path.insert(\n    0, str(ROOT / "%s" / "hooks"))' % c_, 1),
           ('g = open(ROOT / "%s\\\\hooks" / "a.py")' % c_, 1)]
    for i, (t, ln) in enumerate(put):
        check("the guards' folder put on the import path or read by code is found, at its statement's first line (case %d)" % (i + 1),
              guards_reached({"f.py": t}) == [("f.py", ln)], guards_reached({"f.py": t}))
    words = ['"""the guards under %s/hooks are read by sys.path and open"""' % c_, "x = 1  # sys.path.insert(0, %s/hooks): a comment" % c_, 'p = (HOME / "%s" / "projects").read_text()' % c_,
             'hooks = ("a", "b")\nsys.path.insert(0, hooks)', 'SETUP = ("CLAUDE.md", "%s/hooks")' % c_]
    check("what names it in words, reaches another folder of the editor, joins a word alone, or names the folder reaching nothing is not found",
          guards_reached({"f%d.py" % i: t for i, t in enumerate(words)}) == [], guards_reached({"f%d.py" % i: t for i, t in enumerate(words)}))
    setup_in = ["CLAUDE.md", ".claude/hooks/x.py", ".claude/settings.json", "docs/design_log.md"]
    setup_out = ["docs/install.md", "app/claude.py", "docs/design_log.md.bak", "app/CLAUDE.md", "README.md"]
    check("THE SETUP TRACKED IS FOUND: its instructions, a file under its guards' folder, its editor's settings, its design log", setup_tracked(setup_in) == sorted(setup_in), setup_tracked(setup_in))
    check("...and what is not the setup is not: the install manual, a module named for the editor, a name that only begins as one, the instructions' name in a folder",
          setup_tracked(setup_out) == [], setup_tracked(setup_out))
    return not fails


def main():
    if not _selftest():
        print("RESULT: FAILURES in the rig")
        return 1
    texts = held()
    got = found(texts)
    got += [(rel, ln, "the guards' folder reached by the product's code") for rel, ln in guards_reached({r: t for r, t in texts.items() if r.startswith(("app/", "library/"))})]
    got += [(rel, ln, "a person") for rel, ln in persons(texts)]
    got += [(rel, 0, "the setup tracked (paths.SETUP): an installation's own, never the product's") for rel in setup_tracked(listed())]
    for rel, ln, shape in sorted(got):
        print("FOUND  %s:%d  %s" % (rel, ln, shape))
    print("RESULT:", "ALL PASS - %d files of the public part read, nothing found" % len(texts) if not got else "FAILURES: %d found in the public part (above)" % len(got))
    return 0 if not got else 1


if __name__ == "__main__":
    sys.exit(main())
