"""THE TRIPWIRE (2026-10-10: a candle is one concept at every size, so no code branches on a candle's duration):
every piece of code that tells candle sizes apart, names a size specially, or carries a minute or a day as a built-in
unit of time is a MARK. The marks found today are listed in app/tripwire_known.txt, file by file and rule by rule; the gate
(app/supervisor.py GATE_RIGS) runs this file and goes red when any count differs from the list - a new mark refuses the change, a
removed one asks for the list to be lowered (`--shrink`) - so the list only ever shrinks, and "done" is a number: 0 marks left.

What is read: the code. Comments and docstrings are never marks (Python's own tokenizer separates them; the page's comments are cut by a
scanner that knows its strings and template literals). The words and names are looked for in the code's names, never inside text a
string carries (a rig's description, an error message); a size compared with or looked up by a named size is looked for with the
strings kept ("1D" in `res == "1D"` is the mark). Exempt, whole files, each with its reason: the RAW LAYER - Polygon's replies kept
exactly as sent (their two shapes, a session's whole market and a security's month, are Polygon's facts, never ours to reshape).

A DAY STANDING IN FOR A MOMENT (2026-10-11: everything is a point in time; found after a basket's birth was found stamped
as the 16:00 close of a date - hours before the 1-day candle it was chosen from could be known - and no rule here saw it): inside the
app, time is a moment; a trading day is the calendar's own fact (library/exchange_time.py: its sessions, their opens and closes, the
one door where a person's date becomes a moment) and a label shown to a person. Everywhere else a day used as time is a mark: the
calendar's day handles asked outside it (a date turned into a moment by picking its open, close or end; a day's index; today's date),
a list of trading days or a day's index or label read as time, a name that makes the day the unit (first_day, day_end, nDays,
today). Rigs are not read for these (a test world is written by its dates: the functions named _selftest / selftest / _rig* / test* / *_selftest,
the command-line block, the rig files), nor is the calendar itself.

THE WORDS ON THE SCREEN: a size class named in words a person reads - a title, a label or the text of the page, a string its script shows, a
message the server says - divides the candles as surely as code does, and the code rules never read words. One rule reads them, in a view
of its own that keeps them and cuts every comment and docstring: the page's HTML, the strings of its script and the server's strings outside
its rigs. The suite's words are its own (a step's name, its note) and are not read.

A VALUE KEPT BY HAND (2026-10-31, the treemap one day back on live: "RuntimeError: OrderedDict mutated during iteration"): the server
answers each request on its own thread, so what a module keeps between requests is shared by them all; it is kept in the one locked
memory (library/memo.py, the only file exempt). An OrderedDict or an eviction of the oldest by hand (next(iter(...)), .popitem())
anywhere else is a mark, and the list holds none.

THE PAGE'S NOW IS THE INSTANCE'S: an instance can stand at a moment (a proving instance, a research bench), and a page that read the
browser's date as the market's showed it sessions behind and a session after its moment. What moment it is in the world a page shows is
the instance's, said by the server (instanceNow in the page, /edge); the person's own clock - when the page did or showed something - has
one definition (wallAt in app/core.js); elapsed time is performance.now(). Any other read of the browser's clock in the page's own code
(app/index.html, app/core.js) is a mark, and the list holds none.

THE PAGE HAS ONE WAY TO ASK ITS SERVER: a page opened while a research bench waited on the supervisor's run never came to life - its first
asks were bare fetches, and the server's 'not yet' (a failure it says passes) reached readers that took it for an answer. Every ask of the
page goes through askServer (app/core.js), which holds such a read and asks it again; a fetch called anywhere else in the page's own code
(app/index.html, app/core.js - the one call of the transport inside askServer excepted) is a mark, and the list holds none.

  python app/tripwire.py            its rigs, then the scan against the list (the gate's command)
  python app/tripwire.py --report   every mark, file by file, line by line
  python app/tripwire.py --shrink   lower the list to today's counts - refused when any count rose or a new mark appeared
  python app/tripwire.py --first    a rule new to the list: its first counts written, once (the rules already listed only shrink)
"""
import ast
import io
import re
import subprocess
import sys
import tokenize
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
KNOWN = ROOT / "app" / "tripwire_known.txt"

EXEMPT = {
    "library/polygon_fetch.py": "the raw layer: the one ask of Polygon",
    "library/candles_archive.py": "the raw layer: Polygon's replies kept exactly as sent",
    "app/tripwire.py": "the tripwire itself names what it looks for",
}
DAY_EXEMPT = {   # not read for a day standing in for a moment (the size rules still read them)
    "library/exchange_time.py": "the calendar: a trading day is its own fact, and the one door where a date becomes a moment",
    "app/selftest.js": "the UI suite: a rig, its worlds written by their dates",
    "app/suite.py": "the UI suite's runner: a rig",
    "app/size_rig.py": "the same-at-every-size rig",
    "app/cold_rig.py": "the cold machine's rig",
}
DAY = ("day-api", "day-list", "day-key", "day-word")
KEPT_EXEMPT = {"library/memo.py": "the one locked memory itself"}   # not read for a value kept by hand
MENU_ITEM = re.compile(r'^\s*return html`<option value="\$\{it\.key\}"')   # menuItem, the one maker of a select's option
DEFINITION = ("library/exchange_time.py", re.compile(r'^\s*"m": Unit\("minute", "minute", length=60 \* NS,'))   # the unit's own definition: a minute is sixty seconds, said once, where the units are defined
_CAL = r"(?:\b(?:self\.)?_?cal(?:_[a-z]*|[a-z])?|\b_cal\(\)|\bCalendar\.xnys\(\))\."   # a calendar, as the code names one: cal, cal_, calx, self.cal, self._cal - or asks for one: _cal(), XT.Calendar.xnys()
_RIG = re.compile(r"^_?(?:selftest|rig|test)|^\w*_selftest$")   # a rig, as the code names one: _selftest, _rig_x, test_x - and a part of one, _accessor_selftest

_SIZE = r"(?:1D|1W|1M|1d|1w|1day|1minute|1second|\d+m|\d+h|\d+s)"
RULES = (   # (name, what it is, the pattern, read with the strings kept)
    ("size-list", "a list, set or table of candle sizes",
     r"\b(?:DAILY_RES|INTRA_RES|INTRA_IM|INTRA_BARS|INTRA_BASE|PERIODS|SIZE_MINUTES|WHOLE_MARKET|IV_ORDER)\b", False),
    ("size-compare", "a candle size compared with, or looked up by, a named size",
     r"(?:===?|!==?|\bin\b|\bnot in\b)\s*\(?\s*([\"'])" + _SIZE + r"\1|([\"'])" + _SIZE + r"\2\s*(?:===?|!==?|:)"
     r"|\.endswith\(\s*[\"'][mhsDWM][\"']\s*\)", True),
    ("size-arg", "a candle size named as an argument: a reader, a cut or a store asked for one size by name (2026-11-10: a rule over listings that stopped trading read the store and the cut at a named size, and no rule saw it)",
     r"([\"'])" + _SIZE + r"\1\s*(?=[,)])", True),
    ("size-helper", "a helper that turns a size into minutes or days, or serves one size family",
     r"\b(?:res_minutes|_res_minutes|engine_res|nmin|n_min|day_rows|intraday_candles|period_candles|minute_candles|is_intraday"
     r"|isIntraday|_intra\w*|intradayBars|_daily_of)\b", False),
    ("size-word", "a name that says daily, intraday or minute (one record or one size family special-cased by name)",
     r"\b(?!get(?:UTC)?Minutes\b)\w*(?:[Dd]aily|[Ii]ntraday|DAILY|INTRADAY|[Mm]inute|MINUTE)\w*\b", False),
    ("built-in-unit", "market time converted through a built-in minute, or a session's minutes as a number",
     r"[*/]\s*60_?000\b|\b60_?000\s*[*/]|\b390\b|\b1440\b"
     r"|\b60\s*\*\s*(?:XT\.)?NS\b|\b(?:XT\.)?NS\s*\*\s*60\b|\b60\s*\*\s*1_?000\b|\b60_?000_?000_?000\b", False),   # the minute in other spellings: never a disguise
    ("colour-literal", "a colour written as a literal in code (the page's colours are tokens in its stylesheet, read through var() and tone())",
     r"#(?:[0-9a-fA-F]{6}|[0-9a-fA-F]{3})\b|\brgba?\(\s*\d", True),
    ("day-api", "the calendar's day handles asked outside it: every calendar function that hands out or takes a session's handle - a date "
     "turned into a moment by picking its open, close or end or its wall clock, a day's index or label, an array laid by session, today's date",
     _CAL + r"(?:index|has|open|close|moc_cutoff|parts|part_arrays|opens|closes|dates|period_last|schedule|first_open_after"
     r"|first_cutoff_at_or_after|last_closed|session_at|session_of|overlapping)\b"
     r"|\b(?:XT\.)?(?:parts_ns|day_parts|_day_arrays|days_of|stretch|stretches|session_on_or_before|period_last|session_index|session_stretches"
     r"|session_ends|sessions_closed_by|reached_by|monthly_expiration|et|_begun|_day_slots|_groups|_iso_week|_iso_year)\("
     r"|\bXT\.(?:today|period)\(|\btoday\(\)", False),
    ("day-list", "a list of trading days, or a day's index or label, read as time",
     r"\bdates\s*\[|\bdates\.index\(|\bas_of\(|\.di\b|\bdiStart\b|\.date\b(?!\s*\()|\.dateStart\b", False),
    ("day-key", "a trading day's list, index or label looked up by its key",
     r"\[\s*([\"'])(?:dates|date|di|dateStart|diStart)\1\s*\]", True),
    ("day-word", "a name that makes the day the unit of time",
     r"\b(?!(?:get|set)(?:UTC)?(?:Date|Day)\b|to(?:Locale)?DateString\b|dateStyle\b)(?:\w+_(?:day|days|date|dates)|(?:day|days|date|dates)_\w+"
     r"|[a-z]\w*(?:Day|Days|Date|Dates)\w*|(?:day|days|date|dates)[A-Z]\w*)\b|\btoday\b|\b(?:dates|days)\b", False),   # dateIndexOf, dayStartOf too (2026-10-12); Intl's dateStyle is the platform's word
    ("hand-kept", "a value kept between requests by hand - an OrderedDict, an eviction of the oldest - in place of the one locked memory (library/memo.py)",
     r"\bOrderedDict\b|\bnext\(iter\(|\.popitem\(", False),
    ("memo-subscript", "a memo read or written by subscript - a Memo is read by get and written by put; `name[key]` fails only when its line runs",
     None, False),   # read with the file: the names it makes a Memo (marks)
    ("raw-option", "a select's option made anywhere but the one builder (menu, 2026-11-04: nothing a person can select may be meaningless for its subject), so a list held on the page cannot come back quietly",
     r'<option\b|createElement\(\s*"option"\s*\)', True),
    ("plain-name", "a top-level let or var of the page - a name that is none of state, a derivation, a store, a constant or the page's declared memory (memory({...}), app/core.js)",
     r"^(?:let|var)\s", False),   # the page alone (marks): its every top-level name declares its kind
    ("size-said", "a word on the screen that names a size class - daily or intraday in a title, a label, the page's text, a string its script shows or a message the server says",
     r"(?i)\b(?:daily|intra-?day)\b", "said"),   # read in the said view: the words kept, every comment and docstring cut
    ("twice-named", "a top-level function or var of the page's one scope declared a second time - the page's scripts, app/core.js and the sidecars it loads share one global scope, so the later declaration silently replaces the earlier for every caller, across files too",
     None, False),   # the whole scope at once (twice_marks): each declaration after a name's first, in the scope's load order
    ("page-clock", "the browser's clock read by the page's own code: what moment it is in the market is the instance's (instanceNow - the server's now, the moment an instance stands at), elapsed time is performance.now(), and the person's own clock is wallAt / wallNow (app/core.js), its one definition - so a page set to a moment can never read the browser's date as the world's",
     r"\bDate\.now\s*\(|\bnew\s+Date\b(?!\s*\(\s*[^\s)])|(?<![\w.$])Date\s*\(\s*\)|\bperformance\.timeOrigin\b", False),   # the page's own code alone (PAGE_OWN)
    ("page-ask", "an ask of the server made by the page's own code past its one way to ask (askServer, app/core.js): a bare fetch meets no rule for a failure the server says passes, so the server's 'not yet' - a research bench waiting on the supervisor's run, no dataset yet - would reach a reader that takes it for an answer and the page would stand dead",
     r"(?<![\w$])fetch\s*\(", False),   # the page's own code alone (PAGE_OWN), the one call of the transport its own
    ("ask-waiter", "a read the page asks that names no waiter: every read names the pane, panel or chip that waits on it (askServer's of, app/core.js) - one that names none is refused at run time, and a hold of it would be said nowhere a person looks",
     None, False),   # the page's own code alone (PAGE_OWN): each call of askServer whose arguments name neither `of` nor a method (a write is never held) - waiter_marks
    ("start-read", "a read of the page's start the start does not wait for: the page is the waiter only of the reads boot awaits before its end (startAsk, app/core.js, the one ask that names it; each of its calls awaited, alone or in an awaited Promise.all) - a read named the page and not awaited, held past boot, keeps the start and its block over a page that is laid and working",
     None, False),   # the page's own code alone (PAGE_OWN): a waiter "page" named anywhere but startAsk's definition, and a call of startAsk not awaited - start_marks
    ("page-markup", "markup written into the page past its one way (html`...` makes it, every value in it text; setHtml, app/core.js, its one write): any other write of markup - innerHTML, outerHTML, insertAdjacentHTML, document.write, a parser, d3's .html - would read a word as markup, so a name holding <img onerror> would run in a page that can post orders",
     r"\.(?:innerHTML|outerHTML)\s*\+?=(?!=)|\b(?:insertAdjacentHTML|createContextualFragment|setHTMLUnsafe|DOMParser|srcdoc)\b|\bdocument\.write(?:ln)?\s*\(|\.html\s*\(", False),   # the page's own code alone (PAGE_OWN), the one write its own
)
PAGE_OWN = ("app/core.js", "app/index.html")   # the page's own code, what a person reads; the suite and the study time their own waits by the clock they like, and rig the server's replies under the page's one way to ask
CLOCK_DEFINITION = ("app/core.js", re.compile(r"^function wallAt\(t\) \{ return performance\.timeOrigin \+ t; \}"))   # the person's clock, defined once
ASK_DEFINITION = ("app/core.js", re.compile(r"^\s*const r = await window\.fetch\(input, init\);"))   # the page's one way to ask its server: its one call of the transport
MARKUP_DEFINITION = ("app/core.js", re.compile(r"^\s*function setHtml\(el, v\) \{ el\.innerHTML = "))   # the page's one write of markup
SAID_EXEMPT = {"app/selftest.js": "the UI suite: a step's name and note are the suite's own words, not the page's"}
PAGE = "app/index.html"
_RX = [(name, re.compile(rx), keep) for name, _what, rx, keep in RULES if rx is not None]
_MEMO_MADE = re.compile(r"^\s*(\w+)\s*=\s*Memo\(", re.M)
_TOP_DECLARED = re.compile(r"^(?:async\s+)?function\s*\*?\s*([\w$]+)\s*\(|^var\s+([\w$]+)")   # a top-level function or var: at the line's start (a nested one is its function's own)
SCOPE = ("app/core.js", PAGE, "app/selftest.js", "app/study.js")   # THE PAGE'S ONE SCOPE, in the order its scripts load: core.js, the page's own, then the sidecars it appends
def _in_call(line, at):
    """Is the text at `at` inside a call's parentheses: the innermost bracket open before it a '(' that follows a name, a ')' or a ']'?"""
    depth = 0
    for k in range(at - 1, -1, -1):
        ch = line[k]
        if ch in ")]}":
            depth += 1
        elif ch in "([{":
            if depth == 0:
                return ch == "(" and k > 0 and (line[k - 1].isalnum() or line[k - 1] in "_)]")
            depth -= 1
    return False


_LOOP = re.compile(r"\bfor\s+[\w\s,()\[\]]*$")             # the text before `in (...)` names a loop's target: iteration, not a comparison


def _blank(chars, a, b):
    for k in range(a, min(b, len(chars))):
        if chars[k] != "\n":
            chars[k] = " "


def _py_views(text):
    """(the code with its strings, the code without them) - comments and docstrings blanked in both, the same lines and columns."""
    try:
        toks = list(tokenize.generate_tokens(io.StringIO(text).readline))
    except (tokenize.TokenError, SyntaxError, IndentationError):
        return text, text
    starts = [0]
    for line in text.splitlines(keepends=True):
        starts.append(starts[-1] + len(line))
    at = lambda rc: starts[rc[0] - 1] + rc[1]
    code, bare = list(text), list(text)
    prev = tokenize.NEWLINE
    fstr = getattr(tokenize, "FSTRING_MIDDLE", None)
    for i, tok in enumerate(toks):
        a, b = at(tok.start), at(tok.end)
        if tok.type == tokenize.COMMENT:
            _blank(code, a, b)
            _blank(bare, a, b)
        elif tok.type == tokenize.STRING:
            nxt = next((t.type for t in toks[i + 1:] if t.type != tokenize.COMMENT), tokenize.NEWLINE)
            if prev in (tokenize.NEWLINE, tokenize.NL, tokenize.INDENT, tokenize.DEDENT, tokenize.ENCODING) and nxt in (tokenize.NEWLINE, tokenize.ENDMARKER):
                _blank(code, a, b)                               # a statement that is only a string: a docstring
                _blank(bare, a, b)
            else:
                q = re.match(r"[rbuRBUfF]*('''|\"\"\"|'|\")", tok.string)
                n = len(q.group(0)) if q else 1
                _blank(bare, a + n, b - len(q.group(1)) if q else b - 1)   # the text it carries, its quotes kept
        elif fstr is not None and tok.type == fstr:
            _blank(bare, a, b)                                   # an f-string's text (its {expressions} stay code)
        if tok.type not in (tokenize.COMMENT, tokenize.NL):
            prev = tok.type
    return "".join(code), "".join(bare)


_RE_AFTER = set("(,=:[!&|?{};+-*%<>~^")                   # a / after one of these starts a regex literal (an expression begins there), never a division
_RE_WORDS = {"return", "typeof", "case", "do", "else", "in", "of", "new", "delete", "void", "throw", "instanceof", "yield", "await"}


def _regex_end(text, i):
    """The end of the regex literal that starts at text[i] (a /): its closing / - not one escaped or inside a [class] - and its flags;
    None when the line ends first (then the / is no regex)."""
    j, cls, n = i + 1, False, len(text)
    while j < n and text[j] != "\n":
        ch = text[j]
        if ch == "\\":
            j += 2
            continue
        if ch == "[":
            cls = True
        elif ch == "]":
            cls = False
        elif ch == "/" and not cls:
            j += 1
            while j < n and (text[j].isalnum() or text[j] in "_$"):
                j += 1
            return j
        j += 1
    return None


def _js_views(text):
    """(the code with its strings, the code without them) for the page and the suite: // and /* */ comments and <!-- --> blanked in
    both; a string's and a regex literal's text blanked in the second (a quote inside a regex opens no string); a template literal's
    ${expressions} kept as code."""
    code, bare = list(text), list(text)
    i, n = 0, len(text)
    stack = []                                    # open quotes; "{" marks a ${...} expression inside a template literal
    last, word = "", ""                           # the last character of code read (outside comments and spaces), and the word it ends
    while i < n:
        ch = text[i]
        top = stack[-1] if stack else None
        if top in ("'", '"', "`"):
            if ch == "\\":
                _blank(bare, i, i + 2)
                i += 2
                continue
            if top == "`" and text.startswith("${", i):
                stack.append("{")
                i += 2
                continue
            if ch == top or (ch == "\n" and top != "`"):
                stack.pop()
            elif ch != "\n":
                bare[i] = " "
            i += 1
            continue
        if ch in "'\"`":
            stack.append(ch)
            last, word = ch, ""
            i += 1
            continue
        if top == "{" and ch == "}":
            stack.pop()
            last, word = "`", ""
            i += 1
            continue
        if ch == "{" and top == "{":
            stack.append("{")
            last, word = ch, ""
            i += 1
            continue
        if ch == "/" and not text.startswith("//", i) and not text.startswith("/*", i) and (last == "" or last in _RE_AFTER or word in _RE_WORDS):
            j = _regex_end(text, i)
            if j is not None:
                _blank(bare, i + 1, j)
                last, word = "/", ""
                i = j
                continue
        if text.startswith("//", i) and (i == 0 or text[i - 1] != ":"):
            j = text.find("\n", i)
            j = n if j < 0 else j
            _blank(code, i, j)
            _blank(bare, i, j)
            i = j
            continue
        for a, b in (("/*", "*/"), ("<!--", "-->")):
            if text.startswith(a, i):
                j = text.find(b, i + len(a))
                j = n if j < 0 else j + len(b)
                _blank(code, i, j)
                _blank(bare, i, j)
                i = j
                break
        else:
            if not ch.isspace():
                word = word + ch if (ch.isalnum() or ch in "_$") else ""
                last = ch
            i += 1
    return "".join(code), "".join(bare)


def _said_view(name, text):
    """THE WORDS A PERSON READS, the same lines and columns: a Python file's code with its strings (comments and docstrings cut); a page with its
    HTML kept - its titles, labels and text - its <!-- --> and stylesheet comments cut and each script read with its strings kept and its
    comments cut; a script the same."""
    if name.endswith(".py"):
        return _py_views(text)[0]
    if not name.endswith(".html"):
        return _js_views(text)[0]
    out = list(text)
    for m in re.finditer(r"<!--.*?-->", text, re.S):
        _blank(out, m.start(), m.end())
    for m in re.finditer(r"<style\b[^>]*>(.*?)</style>", text, re.S):
        for c in re.finditer(r"/\*.*?\*/", m.group(1), re.S):
            _blank(out, m.start(1) + c.start(), m.start(1) + c.end())
    for m in re.finditer(r"<script\b[^>]*>(.*?)</script>", text, re.S):
        out[m.start(1):m.end(1)] = list(_js_views(m.group(1))[0])
    return "".join(out)


def _scripts_only(text):
    """A page with everything outside its <script> blocks blanked (the same lines): its HTML is words on the screen, not code."""
    out = list(text)
    pos = 0
    for m in re.finditer(r"<script\b[^>]*>(.*?)</script>", text, re.S):
        _blank(out, pos, m.start(1))
        pos = m.end(1)
    _blank(out, pos, len(text))
    return "".join(out)


PAGE_READ = ("app/index.html", "app/core.js", "app/selftest.js")   # the page's files this reads: the page, its core, the suite


def reads(rel):
    """THE FILES THE TRIPWIRE READS, ONE DEFINITION (a path relative to the checkout, with forward slashes): every Python file under
    library/ and app/ and the page's files (PAGE_READ), none exempt. The gate's scan reads it through files(); the editor's hook
    (.claude/hooks/size_edit.py) asks it of the file an edit would change, so an edit is refused at the editor wherever the gate would."""
    if rel in EXEMPT:
        return False
    return rel in PAGE_READ or (rel.endswith(".py") and rel.startswith(("library/", "app/")))


def files():
    """The code git holds (committed or staged) - the gate's worktree holds exactly these, so a local run counts what the gate counts:
    every file the tripwire reads (reads); never a scratch file lying beside them."""
    git = subprocess.run(["git", "ls-files", "--cached", "library", "app"], cwd=str(ROOT), capture_output=True, text=True, check=True)
    return [ROOT / n for n in sorted(git.stdout.splitlines()) if reads(n) and (ROOT / n).exists()]


def _rig_lines(text):
    """The lines of a Python file's rigs: its functions named _selftest / selftest / _rig* / test* / *_selftest (and all inside them) and its
    command-line block (`if __name__ == ...`)."""
    out = set()
    try:
        tree = ast.parse(text)
    except SyntaxError:
        return out
    for node in ast.walk(tree):
        rig = isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and _RIG.match(node.name)
        main = isinstance(node, ast.If) and isinstance(node.test, ast.Compare) and getattr(node.test.left, "id", None) == "__name__"
        if rig or main:
            out.update(range(node.lineno, (node.end_lineno or node.lineno) + 1))
    return out


def marks(name, text):
    """Every mark in one file's text: [(rule, line number, the line as written)] - a piece of code counted once, under the first rule
    (in RULES' order) that finds it."""
    code, bare = _py_views(text) if name.endswith(".py") else _js_views(_scripts_only(text) if name.endswith(".html") else text)
    src = text.splitlines()
    views = {True: code.splitlines(), False: bare.splitlines(), "said": _said_view(name, text).splitlines()}
    rigs = _rig_lines(text) if name.endswith(".py") else set()
    found = []
    for ln in range(1, len(views[True]) + 1):
        taken = []
        for rule, rx, keep in _RX:
            if rule in DAY and (name in DAY_EXEMPT or ln in rigs):
                continue                                     # the calendar, the rig files and a file's own rigs write days by their dates
            if rule == "hand-kept" and name in KEPT_EXEMPT:
                continue                                     # the one locked memory keeps its values in an OrderedDict, under its lock
            if rule == "plain-name" and name != PAGE:
                continue                                     # THE PAGE'S MEMORY IS DECLARED (2026-11-02): the page's top-level names; a rig's locals are its own
            if rule == "size-said" and (name in SAID_EXEMPT or ln in rigs):
                continue                                     # the suite's words and a file's own rigs (their descriptions) are not the words on the screen
            if rule == "page-clock" and (name not in PAGE_OWN or (name == CLOCK_DEFINITION[0] and CLOCK_DEFINITION[1].match(src[ln - 1]))):
                continue                                     # THE PAGE'S NOW IS THE INSTANCE'S: read in the page's own code alone, the person's clock's one definition its own
            if rule == "page-ask" and (name not in PAGE_OWN or (name == ASK_DEFINITION[0] and ASK_DEFINITION[1].match(src[ln - 1]))):
                continue                                     # THE PAGE HAS ONE WAY TO ASK ITS SERVER: read in the page's own code alone, its one call of the transport its own
            if rule == "page-markup" and (name not in PAGE_OWN or (name == MARKUP_DEFINITION[0] and MARKUP_DEFINITION[1].match(src[ln - 1]))):
                continue                                     # THE PAGE ESCAPES EVERY WORD IT WRITES: read in the page's own code alone, its one write of markup its own
            line = views[keep][ln - 1] if ln <= len(views[keep]) else ""
            for m in rx.finditer(line):
                if any(m.start() < b and a < m.end() for a, b in taken):
                    continue
                if rule == "size-compare" and _LOOP.search(line[:m.start()]):
                    continue                                 # `for size in ("15m", "1D")`: the same thing done at every size - the opposite of a split
                if rule == "size-arg" and not _in_call(line, m.start()):
                    continue                                 # a size held in a tuple, a list or a membership test is not an argument
                if rule == "raw-option" and name == PAGE and MENU_ITEM.match(src[ln - 1]):
                    continue                                 # the one builder's own line
                if rule == "built-in-unit" and name == DEFINITION[0] and DEFINITION[1].match(src[ln - 1]):
                    continue                                 # the minute's own definition in the unit table - the one place a unit is said
                taken.append((m.start(), m.end()))
                found.append((rule, ln, src[ln - 1].strip() if ln <= len(src) else ""))
    memos = sorted(set(_MEMO_MADE.findall(bare))) if name.endswith(".py") else []
    if memos:                                                # A MEMO READ BY SUBSCRIPT (2026-10-31): the names this file makes a Memo, read or written with []
        rx_m = re.compile(r"(?<![\w.])(?:" + "|".join(re.escape(n) for n in memos) + r")\s*\[")
        for ln, line in enumerate(views[False], 1):
            for _m in rx_m.finditer(line):
                found.append(("memo-subscript", ln, src[ln - 1].strip() if ln <= len(src) else ""))
    if name in PAGE_OWN:
        found.extend(waiter_marks(bare, src))
        found.extend(start_marks(code, bare, src))
    return found


_ASK_CALL = re.compile(r"(?<![\w$.])askServer\s*\(")
_NAMES_WAITER = re.compile(r"\bof\b\s*[:,}]|\bmethod\s*:")


def waiter_marks(bare, src):
    """EVERY READ NAMES ITS WAITER: [("ask-waiter", line, the line)] at each call of askServer in the page's own code (its strings and comments
    blanked: bare) whose arguments, read to the call's closing parenthesis, name no `of` (its waiter) and no method (a write, never held)."""
    out = []
    for m in _ASK_CALL.finditer(bare):
        if re.search(r"\bfunction\s+$", bare[max(0, m.start() - 20):m.start()]):
            continue                                         # its definition
        depth, j = 1, m.end()
        while j < len(bare) and depth:
            depth += {"(": 1, ")": -1}.get(bare[j], 0)
            j += 1
        if not _NAMES_WAITER.search(bare[m.end():j]):
            ln = bare.count("\n", 0, m.start()) + 1
            out.append(("ask-waiter", ln, src[ln - 1].strip() if ln <= len(src) else ""))
    return out


_PAGE_NAMED = re.compile(r"\bof\s*:\s*([\"'])page\1")
_START_ASK = re.compile(r"(?<![\w$.])startAsk\s*\(")
_START_DEF = re.compile(r"\bfunction\s+startAsk\s*\(")
_AWAIT_ALL = re.compile(r"\bawait\s+Promise\.all\s*\(\s*\[")


def start_marks(code, bare, src):
    """THE PAGE WAITS ONLY ON THE READS ITS START AWAITS: [("start-read", line, the line)] at a waiter "page" named anywhere but startAsk's
    definition (core.js; code: strings kept - askServer refuses it there at run time too), and at a call of startAsk (bare: strings blanked) that is neither awaited itself nor an element of
    an awaited Promise.all([...])."""
    out, line_of = [], (lambda i: bare.count("\n", 0, i) + 1)
    for m in _PAGE_NAMED.finditer(code):
        ln = line_of(m.start())
        if ln > len(src) or not _START_DEF.search(src[ln - 1]):
            out.append(("start-read", ln, src[ln - 1].strip() if ln <= len(src) else ""))
    spans = []
    for m in _AWAIT_ALL.finditer(bare):
        depth, j = 1, m.end()
        while j < len(bare) and depth:
            depth += {"[": 1, "]": -1}.get(bare[j], 0)
            j += 1
        spans.append((m.end(), j))
    for m in _START_ASK.finditer(bare):
        ln = line_of(m.start())
        if re.search(r"\bfunction\s+$", bare[max(0, m.start() - 20):m.start()]):
            continue                                         # its definition
        awaited = re.search(r"\bawait\s*$", bare[max(0, m.start() - 12):m.start()]) is not None
        if not awaited and not any(a <= m.start() < b for a, b in spans):
            out.append(("start-read", ln, src[ln - 1].strip() if ln <= len(src) else ""))
    return out


def twice_marks(texts):
    """A NAME OF THE PAGE'S SCOPE HAS ONE DECLARATION: {file: text} of the scope's files -> [(file, rule, line number, the line)], one at each
    top-level function or var whose name an earlier line, or a file loading earlier, already declared - a later one replaces it for every caller."""
    seen, found = set(), []
    for name in SCOPE:
        if name not in texts:
            continue
        text = texts[name]
        bare = _js_views(_scripts_only(text) if name.endswith(".html") else text)[1]
        src = text.splitlines()
        for ln, line in enumerate(bare.splitlines(), 1):
            m = _TOP_DECLARED.match(line)
            if m is None:
                continue
            n = m.group(1) or m.group(2)
            if n in seen:
                found.append((name, "twice-named", ln, src[ln - 1].strip() if ln <= len(src) else ""))
            seen.add(n)
    return found


def _scope_texts():
    held = set(subprocess.run(["git", "ls-files", "--cached", "app"], cwd=str(ROOT), capture_output=True, text=True, check=True).stdout.splitlines())
    return {n: (ROOT / n).read_text(encoding="utf-8") for n in SCOPE if n in held and (ROOT / n).exists()}


def scan():
    """{(file, rule): count} over every scanned file, and the page's one scope read whole."""
    counts = {}
    for p in files():
        rel = p.relative_to(ROOT).as_posix()
        for rule, _ln, _line in marks(rel, p.read_text(encoding="utf-8")):
            counts[(rel, rule)] = counts.get((rel, rule), 0) + 1
    for rel, rule, _ln, _line in twice_marks(_scope_texts()):
        counts[(rel, rule)] = counts.get((rel, rule), 0) + 1
    return counts


def read_known(path=KNOWN):
    out = {}
    if path.exists():
        for line in path.read_text(encoding="utf-8").splitlines():
            line = line.split("#", 1)[0].strip()
            if line:
                f, r, c = line.split()
                out[(f, r)] = int(c)
    return out


def compare(now, known):
    """(rose, fell): every (file, rule) whose count is above the list (a new mark included) and every one below it."""
    keys = set(now) | set(known)
    rose = sorted((k, known.get(k, 0), now.get(k, 0)) for k in keys if now.get(k, 0) > known.get(k, 0))
    fell = sorted((k, known.get(k, 0), now.get(k, 0)) for k in keys if now.get(k, 0) < known.get(k, 0))
    return rose, fell


HEAD = """# THE TRIPWIRE'S LIST (app/tripwire.py) - every mark of code that tells candle sizes apart or uses a day where a moment belongs, file
# by file and rule by rule, as it stands today. The gate goes red when the code's count for any line differs: a new mark refuses the change; a removed one asks for this
# list to be lowered with `python app/tripwire.py --shrink`, which never raises a count. A line leaves when its count reaches 0; the
# rebuild is done when this list is empty.
# Rules: %s
""" % "; ".join("%s = %s" % (n, w) for n, w, _r, _k in RULES)


def write_known(counts, path=KNOWN):
    body = "".join("%-40s %-14s %5d\n" % (f, r, c) for (f, r), c in sorted(counts.items()) if c > 0)
    path.write_text(HEAD + body, encoding="utf-8")


def _selftest():
    ok = True

    def check(name, cond, note=""):
        nonlocal ok
        print(("PASS " if cond else "FAIL ") + name + ("" if cond else "  -- %s" % (note,)))
        ok = ok and bool(cond)

    py = '''"""A docstring that says daily and intraday and res == "1D" - never a mark."""
# a comment: isIntraday, DAILY_RES, x // 60000 - never a mark
DAILY_RES = ("1D", "1W", "1M")
def daily(name):
    """its docstring: intraday"""
    return name
if res == "1D" or res in ("1W", "1M") or size.endswith("m"):
    n = res_minutes(res)
t = int(c["t"] // 60000)
page.goto(url, timeout=60000)
raise ValueError("a candle size is 1D, 1W, 1M or Nm - daily or intraday")
print(f"daily {res_minutes}")
'''
    got = marks("x.py", py)
    by = {}
    for r, ln, _ in got:
        by.setdefault(r, []).append(ln)
    check("Python: the size list, the size word in a name, two comparisons and an endswith, the helper (twice), the minute conversion",
          by.get("size-list") == [3] and by.get("size-word") == [4] and by.get("size-compare") == [7, 7, 7] and by.get("size-helper") == [8, 12]
          and by.get("built-in-unit") == [9], by)
    argd = marks("x.py", 'rows = read_ints("1D", t)\nw = slots(cal, a, b, size="1h")\nx = "1D"\ny = f(res == "1D")\nfor s in ("15m", "1D"):\nz = g(h(x), "4h")\n')
    check("A SIZE NAMED AS AN ARGUMENT (2026-11-10): a reader asked for one size by name, a cut at a keyword's size - marks; a size only held, or compared, is not this rule's",
          sorted(ln for r, ln, _ in argd if r == "size-arg") == [1, 2, 6], argd)
    check("Python: comments, docstrings, a timeout of 60000 ms and the text of an error message are never marks of the code rules",
          not any(ln in (1, 2, 5, 10, 11) for r, ln, _ in got if r != "size-said"), got)
    check("THE WORDS ON THE SCREEN: an error message and a printed line that say daily or intraday are marks, one a word; a docstring and a comment never are",
          sorted(ln for r, ln, _ in got if r == "size-said") == [11, 11, 12], got)
    js = '''// isIntraday in a comment
/* DAILY_RES
   intraday */
if (isIntraday() && res === "1D") { x = t / 60000; }
const s = "isIntraday intraday daily";
const h = `<b>${isIntraday() ? "1h" : "daily"}</b>`;
<!-- intraday -->
'''
    got = marks("x.js", js)
    said = sorted(ln for r, ln, _ in got if r == "size-said")
    got = [g for g in got if g[0] != "size-said"]
    lines = sorted((r, ln) for r, ln, _ in got)
    check("the page: the branch, the size comparison and the minute conversion on one line; inside a template literal the branch and the size it picks",
          lines == [("built-in-unit", 4), ("size-compare", 4), ("size-compare", 6), ("size-helper", 4), ("size-helper", 6)], lines)
    check("a script's words: a string and a template literal that say daily or intraday are marks; a name (isIntraday) and every comment are not",
          said == [5, 5, 6], said)
    html = '''<div title="rebalanced daily, intraday too">1D</div>
<script>
if (isIntraday()) { }
</script>
<p>isIntraday</p>
'''
    got = marks("x.html", html)
    check("a page: its HTML is words on the screen - only the script inside it is read for code", [(r, ln) for r, ln, _ in got if r != "size-said"] == [("size-helper", 3)], got)
    check("a page's words: a title that says daily and intraday is two marks; a name in its text is none",
          [(r, ln) for r, ln, _ in got if r == "size-said"] == [("size-said", 1), ("size-said", 1)], got)
    words = '''<style>
  .a { color: red; }   /* a daily comment */
</style>
<!-- an intraday comment -->
<label title="each candle from its end">x</label>
<script>
// daily in a comment
const w = "the day's candle";
</script>
'''
    check("a page's comments are not on the screen - a stylesheet's, the HTML's and a script's; words with no size class are none",
          not [g for g in marks("x.html", words) if g[0] == "size-said"], marks("x.html", words))
    check("the suite's words are its own: a step's note that says daily is no mark there",
          not [g for g in marks("app/selftest.js", 'log(ok, "the daily candles");\n') if g[0] == "size-said"])
    rx = '''const t = `<b title="${s.replace(/"/g, "&quot;")}">x</b>`;
if (isIntraday()) { }
const r = a / b / c, q = s.split(/[/'`]/), u = isIntraday();
return /\\/'/.test(x) && isIntraday();
'''
    got = sorted((r, ln) for r, ln, _ in marks("x.js", rx))
    check("A REGEX LITERAL is no string: a quote inside one (in a template's ${}, a [class], escaped) hides no code after it; a division is no regex",
          got == [("size-helper", 2), ("size-helper", 3), ("size-helper", 4)], got)
    plain = '''<script>
let _kept = null;
var _seen = 0;
memory({ _hit: [] });
function f() { let k = 0; return k; }
const g = (() => { let kept = null; return kept; })();
const s = "let x = 1";
</script>
'''
    check("A PLAIN NAME OF THE PAGE is a mark - a top-level let and var; declared memory, a function's or a closure's own let and a string are not; in a page alone",
          sorted((r, ln) for r, ln, _ in marks(PAGE, plain) if r == "plain-name") == [("plain-name", 2), ("plain-name", 3)]
          and not any(r == "plain-name" for r, _ln, _ in marks("x.html", plain)), marks(PAGE, plain))
    twice = '''<script>
function recipeOf(d) { return d; }
async function savedDo(d) { return d; }
const k = () => { function inner() { return 1; } return inner(); };
  function inner() { return 2; }
const s = "function recipeOf(x) {";
// function savedDo(x) {
function recipeOf(inst) { return inst.recipe; }
</script>
'''
    check("A PAGE'S FUNCTION DECLARED TWICE is a mark at its second declaration - a nested function, a string and a comment are not",
          [(f_, ln) for f_, r, ln, _ in twice_marks({PAGE: twice})] == [(PAGE, 8)], twice_marks({PAGE: twice}))
    core_ = "function needPane() { return 1; }\nvar shared = 1;\n"
    page_ = "<script>\nfunction recipeOf(d) { return d; }\nasync function needPane() { return 2; }\n</script>\n"
    side_ = "var shared = 2;\nfunction recipeOf(z) { return z; }\nfunction alone() { return 0; }\n"
    got_ = sorted((f_, ln) for f_, r, ln, _ in twice_marks({"app/core.js": core_, PAGE: page_, "app/selftest.js": side_}))
    check("...AND ACROSS THE PAGE'S ONE SCOPE, A VAR TOO: a page function of a name core.js declares, a sidecar's var and function re-declaring core.js's and the page's are marks, each at the later file; a name declared once is not",
          got_ == [(PAGE, 3), ("app/selftest.js", 1), ("app/selftest.js", 2)], got_)
    clock = '''<script>
const t1 = view.b === "live" ? Date.now() : view.b;
const d = new Date(), e = new Date, f = Date();
const at = new Date(c.t).toISOString(), g = new Date( ms );
const s = "Date.now()"; // Date.now() in a comment
const fresh = wallNow() - t0, w = instanceNow(), p = performance.now();
const o = performance.timeOrigin + p;
</script>
'''
    core = '''function wallAt(t) { return performance.timeOrigin + t; }   // the definition
const x = Date.now();
'''
    got_c = sorted((r, ln) for r, ln, _ in marks(PAGE, clock) if r == "page-clock")
    check("THE PAGE'S NOW IS THE INSTANCE'S: the browser's clock read by the page's own code is a mark - Date.now, a Date made of nothing (with or without its "
          "parentheses), Date() called bare, the timeline's origin; a Date made of a moment, a string, a comment, the two clocks' readers and elapsed time are not",
          got_c == [("page-clock", 2), ("page-clock", 3), ("page-clock", 3), ("page-clock", 3), ("page-clock", 7)], got_c)
    got_k = sorted((r, ln) for r, ln, _ in marks("app/core.js", core) if r == "page-clock")
    check("...the person's clock's one definition in core.js is no mark there, a read beside it is; the suite and any other script are not read for it",
          got_k == [("page-clock", 2)] and not any(r == "page-clock" for r, _ln, _ in marks("app/selftest.js", core + clock)), (got_k, marks("app/selftest.js", core + clock)))
    asks = '''<script>
askServer("/edge").then(r => r.json());
fetch("/members?set=sp500").then(r => r.json()); window.fetch("/x");
const s = "fetch(/saved)"; // fetch("/a") in a comment
prefetch(x); fetchTicker(t); o.refetch(1);
</script>
'''
    core_a = '''    const r = await window.fetch(input, init);   // the one call
  const q = await fetch(url);
'''
    got_a = sorted((r, ln) for r, ln, _ in marks(PAGE, asks) if r == "page-ask")
    check("THE PAGE HAS ONE WAY TO ASK ITS SERVER: a fetch called by the page's own code, bare or through window, is a mark; askServer, a string, a comment and a name that only holds the word are not",
          got_a == [("page-ask", 3), ("page-ask", 3)], got_a)
    got_ak = sorted((r, ln) for r, ln, _ in marks("app/core.js", core_a) if r == "page-ask")
    check("...askServer's one call of the transport in core.js is no mark there, a fetch beside it is; the suite, which rigs the server's replies under it, is not read for it",
          got_ak == [("page-ask", 2)] and not any(r == "page-ask" for r, _ln, _ in marks("app/selftest.js", core_a + asks)), (got_ak, marks("app/selftest.js", core_a + asks)))
    writes = '''<script>
setHtml($("a"), html`<b>${name}</b>`); el.textContent = name; const s = "x.innerHTML = y"; // el.innerHTML = z in a comment
$("b").innerHTML = "<b>" + name + "</b>"; c.outerHTML = w; d.innerHTML += v; if (e.innerHTML == f) { g(); }
h.insertAdjacentHTML("beforeend", v); d3.select(i).html(v); document.write(v); const j = el.innerHTML;
</script>
'''
    core_m = '''  function setHtml(el, v) { el.innerHTML = v == null ? "" : markupOf(v); }   // the one write
  other.innerHTML = v;
'''
    got_m = sorted((r, ln) for r, ln, _ in marks(PAGE, writes) if r == "page-markup")
    check("THE PAGE ESCAPES EVERY WORD IT WRITES: a write of markup by the page's own code past setHtml - innerHTML or outerHTML set or added to, insertAdjacentHTML, d3's .html, document.write - "
          "is a mark; setHtml, textContent, a read of innerHTML, a comparison, a string and a comment are not",
          got_m == [("page-markup", 3), ("page-markup", 3), ("page-markup", 3), ("page-markup", 4), ("page-markup", 4), ("page-markup", 4)], got_m)
    got_mk = sorted((r, ln) for r, ln, _ in marks("app/core.js", core_m) if r == "page-markup")
    check("...setHtml's one write in core.js is no mark there, a write beside it is; the suite, which reads the page as a person would, is not read for it",
          got_mk == [("page-markup", 2)] and not any(r == "page-markup" for r, _ln, _ in marks("app/selftest.js", core_m + writes)), (got_mk, marks("app/selftest.js", core_m + writes)))
    waits = '''<script>
askServer("/a", { of: "map" }); askServer("/b").then(r => r.json());
askServer("/c?x=" + f(y), { method: "POST" }); askServer(u, { of });
const s = "askServer(/d)"; // askServer("/e") in a comment
askServer("/f" + g("(", 1),
  { signal }); function askServer(input, init) { }
</script>
'''
    got_w = sorted((r, ln) for r, ln, _ in marks(PAGE, waits) if r == "ask-waiter")
    check("EVERY READ NAMES ITS WAITER: an ask of the server that names no waiter and no method is a mark, at its line, its arguments read to the call's closing parenthesis across lines; "
          "one naming of, a write, a string, a comment and askServer's own definition are not",
          got_w == [("ask-waiter", 2), ("ask-waiter", 5)], got_w)
    starts = '''<script>
async function boot() {
  startAsk("/a").then(f);
  const [x, z] = await Promise.all([startAsk("/b"), startAsk("/c").catch(g)]);
  const y = await startAsk("/d"); const s = "startAsk(/e)";
  askServer("/f", { of: "page" }); askServer("/g", { of: "map" });
}
</script>
'''
    got_s = sorted((r, ln) for r, ln, _ in marks(PAGE, starts) if r == "start-read")
    check("THE PAGE WAITS ONLY ON THE READS ITS START AWAITS: a call of startAsk not awaited, and a waiter named the page past startAsk, are marks; a call awaited alone or "
          "in an awaited Promise.all, a string and another waiter are not",
          got_s == [("start-read", 3), ("start-read", 6)], got_s)
    named_ = sorted(set(PAGE_OWN) | {PAGE, CLOCK_DEFINITION[0], ASK_DEFINITION[0], MARKUP_DEFINITION[0]} | set(DAY_EXEMPT) | set(SAID_EXEMPT) | set(KEPT_EXEMPT) | {DEFINITION[0]})
    check("THE FILES IT READS ARE ONE DEFINITION (reads, asked by the scan and the editor's hook alike): every file a rule names is read - the page's clock rule's "
          "core.js and page among them; an exempt file, a file outside library/ and app/ and one that is not code are not",
          all(reads(f) for f in named_) and not any(reads(f) for f in list(EXEMPT) + ["docs/design_log.md", "app/tripwire_known.txt", "tools/x.py"]),
          [f for f in named_ if not reads(f)])
    unit = '''    "m": Unit("minute", "minute", length=60 * NS, within="part"),
step = 60 * NS
'''
    check("the minute's own definition in the unit table is no mark there - the same words anywhere else are, and so is a minute used elsewhere in that file",
          [(r, ln) for r, ln, _ in marks(DEFINITION[0], unit)] == [("built-in-unit", 2)] and [(r, ln) for r, ln, _ in marks("x.py", unit)] == [("built-in-unit", 1), ("built-in-unit", 2)])
    loops = '''for sz in ("15m", "1D"):
    run(sz)
if res in ("1W", "1M"):
    pass
kept = [c for c in cands if c["res"] in ("1D",)]
'''
    got = marks("x.py", loops)
    check("a loop over sizes runs the same thing at every size - not a mark; a membership test picking sizes is one, also inside a comprehension",
          sorted((r, ln) for r, ln, _ in got) == [("size-compare", 3), ("size-compare", 5)], got)
    kept = '''from collections import OrderedDict
_C = OrderedDict()
_D = {}
if len(_D) > 8:
    _D.pop(next(iter(_D)))
_C.popitem(last=False)
_M = Memo(8)
'''
    sub = '''_M = Memo(8)
hit = _M.get(k)
if k in _M:
    v = _M[k]
_M[k] = v
other._M[k] = v
x = "_M[k]"
'''
    check("A MEMO READ BY SUBSCRIPT is a mark - its read and its write with []; get, in, another module's attribute and a string are not",
          sorted((r, ln) for r, ln, _ in marks("x.py", sub) if r == "memo-subscript") == [("memo-subscript", 4), ("memo-subscript", 5)], marks("x.py", sub))
    check("A VALUE KEPT BY HAND is a mark - the OrderedDict (imported and made), the oldest evicted by hand both ways; a memo is none; the memo's own file is exempt",
          sorted((r, ln) for r, ln, _ in marks("x.py", kept)) == [("hand-kept", 1), ("hand-kept", 2), ("hand-kept", 5), ("hand-kept", 6)]
          and marks("library/memo.py", kept) == [], marks("x.py", kept))
    day = '''"""A docstring: cal.close(d), dates[k], first_day - never a mark."""
born = cal.close(group["born"])
t1 = XT.stretch(cal, d, d)[1]
k = ds["dates"][-1]
def first_day(recipe):
    return recipe
e = XT.span(cal, t, "1D")
w = dt.date.fromisoformat(x)
raise ValueError("no session on dates[0] for c.date")
def _selftest():
    assert cal.close(d) == XT.stretch(cal, d, d)[1]
def _store_selftest():
    assert cal.close(d) == XT.stretch(cal, d, d)[1]
if __name__ == "__main__":
    print(XT.today())
'''
    got = sorted((r, ln) for r, ln, _ in marks("x.py", day) if r in DAY)   # the day rules alone (its line 7, the one cut at a named size, is a size-arg mark)
    check("a day where a moment belongs: a date's close picked as a birth, a date stretched into time, the dataset's days indexed, a name built on a day, a date parsed - each a mark; the one cut at a size, a docstring and an error's text are not",
          got == [("day-api", 2), ("day-api", 3), ("day-key", 4), ("day-list", 8), ("day-word", 5)], got)
    check("...a file's rigs and its command-line block write their worlds by date: never read for days", not any(ln >= 10 for _r, ln in got), got)
    handles = '''import exchange_time as XT
def held(cal, t, pairs, seen, d, x, names):
    k = XT.session_index(cal, t)
    s, e = XT.session_stretches(cal, 0, k)
    lab = cal.session_of(t)[0]
    n = _cal().index(lab)
    m = XT.Calendar.xnys().session_of(t)
    w = XT.stretches(cal, pairs)
    c = XT.sessions_closed_by(cal, t)
    r = XT.reached_by(cal, seen, list, t)
    q = XT.et(d, "16:00")
    f = XT.monthly_expiration(2026, 11, cal)
    b = XT._begun(cal, [t])
    sp = XT.span(cal, t, x)
    o = candle_store._session_stretches(x)
    i = names.index(x)
    return XT.next_session(cal, t)
'''
    got = sorted(ln for r, ln, _ in marks("x.py", handles) if r == "day-api")
    check("EVERY CALENDAR FUNCTION THAT HANDS OUT OR TAKES A SESSION'S HANDLE is a mark, however the calendar is reached (cal., _cal(), "
          "XT.Calendar.xnys()): a session's index, its stretches by index, a day's label, date pairs, the sessions closed, seen laid by day, a "
          "date's wall clock, an expiry's date, the calendar's own rule for a day - each once; a moment's candle, the store's own helper, a "
          "list's index and a moment's next session are not", got == list(range(3, 14)), got)
    got = [r for r, _ln, _t in marks("library/exchange_time.py", 'x = cal.close(d)\nif res == "1D":\n    pass\n')]
    check("the calendar is not read for days - a trading day is its own fact there - but still for sizes", got == ["size-compare"], got)
    js = '''// c.date in a comment
const today = _etParts(Date.now()).date;
const d = new Date(t); const n = d.getDate() + d.getDay();
const s = "c.date dates[0]";
for (const c of candles) { if (c.di === k) { x = dates[c.di]; } }
const g = bv.dateIndexOf(k), s0 = bv.dayStartOf(k);
const lbl = d.toLocaleString(undefined, { dateStyle: "short" });
'''
    got = sorted((r, ln) for r, ln, _ in marks("x.js", js))
    check("the page: today's date taken from now, a candle's day index and the days list are marks, and so is a name beginning with the day "
          "(dateIndexOf, dayStartOf); the Date object's own calls, Intl's dateStyle and a string's text are not",
          got == [("day-list", 2), ("day-list", 5), ("day-list", 5), ("day-list", 5), ("day-word", 2), ("day-word", 6), ("day-word", 6)], got)
    k = {("a.py", "size-list"): 2, ("a.py", "size-word"): 1}
    rose, fell = compare({("a.py", "size-list"): 2, ("a.py", "size-word"): 1}, k)
    check("the list equal to the code: nothing rose, nothing fell", rose == [] and fell == [])
    rose, fell = compare({("a.py", "size-list"): 3, ("a.py", "size-word"): 1, ("b.py", "size-compare"): 1}, k)
    check("a new mark and a new file's mark: both rose (the gate goes red)", [x[0] for x in rose] == [("a.py", "size-list"), ("b.py", "size-compare")] and fell == [], rose)
    rose, fell = compare({("a.py", "size-list"): 1}, k)
    check("marks removed: they fell (the gate asks for the list to be lowered)", rose == [] and [x[0] for x in fell] == [("a.py", "size-list"), ("a.py", "size-word")], fell)
    return ok


def main():
    args = sys.argv[1:]
    if "--report" in args:
        for p in files():
            rel = p.relative_to(ROOT).as_posix()
            for rule, ln, line in marks(rel, p.read_text(encoding="utf-8")):
                print("%s:%d  %-13s %s" % (rel, ln, rule, line[:160]))
        return 0
    now, known = scan(), read_known()
    rose, fell = compare(now, known)
    if "--first" in args:                                  # a rule's first list, written once from today's code
        listed = {r for _f, r in known}
        new = {n for n, _w, _x, _k in RULES if n not in listed}
        if not new:
            print("refused: every rule is on the list - it only shrinks (--shrink)")
            return 1
        out = dict(known)
        for (f, r), c in now.items():
            if r in new:
                out[(f, r)] = c
        write_known(out)
        print("the first list of %s: %d marks in %d files" % (", ".join(sorted(new)), sum(c for (f, r), c in now.items() if r in new), len({f for f, r in now if r in new})))
        return 0
    if "--shrink" in args:
        if rose:
            for (f, r), a, b in rose:
                print("ROSE %s %s: %d -> %d" % (f, r, a, b))
            print("refused: the list never rises - remove the new marks")
            return 1
        write_known(now)
        print("the list lowered: %d marks left (was %d)" % (sum(now.values()), sum(known.values())))
        return 0
    if not _selftest():
        return 1
    for (f, r), a, b in rose:
        print("NEW MARK %s %s: %d on the list, %d in the code - %s" % (f, r, a, b, dict((n, w) for n, w, _x, _k in RULES)[r]))
    for (f, r), a, b in fell:
        print("REMOVED %s %s: %d on the list, %d in the code - lower the list: python app/tripwire.py --shrink" % (f, r, a, b))
    total = sum(now.values())
    print("TRIPWIRE: %d marks left in %d files%s" % (total, len({f for f, _r in now}), "" if not (rose or fell) else " - the list differs (above)"))
    return 1 if (rose or fell) else 0


if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "library"))
    import env  # noqa: F401                         # a process started here stands where its starter named it (env.stand_as); a hook importing this module stays where it is
    sys.exit(main())
