"""THE SAVED LINES (2026-11-04, the law of 2026-11-03, ONE LANGUAGE: a single definition for every idea, everything else a derivation of
the simplest things or of derivations, never duplicated). A line built once is saved under a name and IS A DEFINITION: change it and
everything that names it changes. One store on the server, one record per name. Inside the language a saved line is named
`$<key>:<numbers>` (indicators.resolve expands it before any parsing); the store keeps names, never expansions, so a line that names
another follows it.

  THE RECORD   {"spec": "sum:{n}(flow)", "words": "net flow", "holes": [{"hole": "n", "words": "candles", "usual": 21}], "shipped": true}
               spec: the line's spec, a fixed number in place, an open one a named hole (one of a machine's numbers, or of a saved line's it
               names); holes: the open numbers, in the order `$key:<numbers>` gives them; a hole's LEAST is the machine's fact, asked of
               indicators.PARAMS and never stored; shipped: the program's own definition (in the seed), derived, never handed in.
  THE SEED     paths.LINES_SEED, tracked: the definitions the program ships. A shipped line IS THE RUNNING PROGRAM'S: read from the code's own checkout, so its definition reaches a machine with the code that
               ships it, a landing, and no other way. Nothing is copied and nothing is written at a start (2026-11-04: a store holding copies let a dev restart rewrite live's dollar volume).
  THE STORE    paths.LINES, per machine and untracked like the saved strategies, holds WHAT IS THE PERSON'S: {"lines": {key: record}, "removed": [a deleted shipped key]}, the person's own lines and edits of shipped ones. No store: nothing is the person's yet.
               The lines are the seed, less what was removed, with what is the person's over it; an edit of a shipped key stands, a deleted shipped key stays deleted.
  SAVING       a save under a shipped key is an edit of that definition; a new line may not take a shipped key's name, nor a measure with
               code of its own, nor the words of another line; what is saved, filled with its usual numbers, is a value line
               (facts.value_spec), or each of a line written for one name (indicators.is_each: a line for every member of a group, the
               line inside one a member's machine reads), with no cycle - and so is every line that names it.

  table(path)                {key: record} as it stands (read only)     every(path)    a copy of it     removed(path)
  holds(key, path)           is this name a saved line
  filled(key, numbers, t)    the record's spec with these numbers in its holes
  usual(key, t)              the name with its usual numbers: '$netflow:21'
  over_window(key, n, t)     the name a window of n candles asks: '$netflow:n'
  stamp(name)                what a measure's name reads now, for a key a kept value is found by: a changed definition is another value
  least(spec, hole, t)       the least a hole may hold: the machine's (indicators.PARAMS)
  served(path)               what /machines and /lines serve: the page's {key: {spec (%d the number), words, usual, least}} and more
  save(key, record, path), delete(key, path)

Run: python lines.py"""
import copy
import re
import sys
from pathlib import Path

import fileio
from memo import Memo
import paths
import said as _said
import env  # noqa: E402,F401                        # where this process stands: where its starter named it, else a session's own (env.stand_as)

PATH = paths.LINES
SEED = paths.LINES_SEED
_KEY = re.compile(r"^[a-z][a-z0-9_]{0,39}$")
_HOLE = re.compile(r"\{([a-z][a-z0-9_]*)\}")
_NUMBERS = re.compile(r"(\$?[a-z][a-z0-9_]*):([^:()~]*)")      # a machine's or a saved line's numbers, as a spec writes them
_NAMES = re.compile(r"\$([a-z][a-z0-9_]*)")
_GROUP_TAG = re.compile(r"~g([A-Za-z0-9_\-]+)")                    # a grouping's recipe, packed
_PARSED = Memo(8)                                               # (the file, its version) -> what it holds: read once per version, by every process's own reader (a save in one process is the next read's in another)


def _path(path):
    return Path(path) if path is not None else PATH


def _parsed(p):
    """What the file holds, or None when it is absent. Read only: every() hands out copies."""
    try:
        st = fileio.stat(p)
    except FileNotFoundError:
        return None
    key = (str(p), st.st_mtime_ns, st.st_size)
    hit = _PARSED.get(key)
    return hit if hit is not None else _PARSED.put(key, fileio.read_json(p))


def _seed(seed=None):
    got = _parsed(Path(seed) if seed is not None else SEED)
    if not isinstance(got, dict) or not all(isinstance(r, dict) and r.get("shipped") is True for r in got.values()):
        raise ValueError("the saved lines' seed is a list of named definitions, each flagged shipped")
    return got


def _store(path=None, seed=None):
    """{"lines": the lines as they stand, "own": what the file holds, "removed"}: the running program's, less what was removed, with what is the person's over them."""
    got = _parsed(_path(path))
    if got is None:
        got = {"lines": {}, "removed": []}
    if not isinstance(got, dict) or not isinstance(got.get("lines"), dict) or not isinstance(got.get("removed"), list):
        raise ValueError("%s is not a store of saved lines: {lines, removed}" % _path(path))
    shipped = {k: r for k, r in _seed(seed).items() if k not in got["removed"]}
    return {"lines": {**shipped, **got["lines"]}, "own": got["lines"], "removed": got["removed"]}


def table(path=None, seed=None):
    return _store(path, seed)["lines"]


def every(path=None, seed=None):
    return copy.deepcopy(table(path, seed))


def removed(path=None):
    return list(_store(path)["removed"])


def holds(key, path=None):
    return key in table(path)


def filled(key, numbers, t=None):
    """The record's spec with `numbers` (their text, as written) in its holes, in the holes' order; a name it names stays a name."""
    t = table() if t is None else t
    if key not in t:
        raise ValueError("no saved line named %r" % key)
    rec = t[key]
    holes = rec["holes"]
    if len(numbers) != len(holes):
        raise ValueError("%s takes %s (%s): got %d" % (rec["words"], "no number" if not holes else "%d number%s" % (len(holes), "" if len(holes) == 1 else "s"),
                                                      ", ".join(h["words"] for h in holes) or "its numbers are fixed", len(numbers)))
    given = {h["hole"]: str(x) for h, x in zip(holes, numbers)}
    return _HOLE.sub(lambda m: given[m.group(1)], rec["spec"])


def _text(x):
    """A number as a spec writes it: a whole one with no point."""
    return str(int(x)) if float(x).is_integer() else str(x)


def _named(key, numbers):
    return "$" + key + (":" + ",".join(numbers) if numbers else "")


def usual(key, t=None):
    t = table() if t is None else t
    if key not in t:
        raise ValueError("no saved line named %r" % key)
    return _named(key, [_text(h["usual"]) for h in t[key]["holes"]])


def over_window(key, n, t=None):
    """The name a measure over a window of n candles asks: its one open number the window's count, a line with its numbers fixed as it is.
    A line with several open numbers has no one count to take: it is asked with them ($key:a,b)."""
    t = table() if t is None else t
    holes = t[key]["holes"]
    if len(holes) > 1:
        raise ValueError("%s takes %d numbers (%s): a window gives it one - ask it with its numbers" % (t[key]["words"], len(holes), ", ".join(h["words"] for h in holes)))
    return _named(key, [_text(n)] if holes else [])


def stamp(name):
    """WHAT A MEASURE'S NAME READS NOW, for the key a kept value is found by: a saved line by its bare key (its number the window's) with its
    expansion beside it, a spec expanded, anything else itself - so a changed definition is another value, never a stale one."""
    import indicators as I
    if holds(name):
        return name + "=" + I.resolve(usual(name))
    return I.resolve(name)


def least(spec, hole, t=None):
    """THE LEAST A HOLE MAY HOLD IS THE MACHINE'S FACT (indicators.PARAMS), never stored: the largest over every place the hole sits, through a
    saved line it fills to that line's own hole. None for a number whose machine states no least."""
    import indicators as I
    t = table() if t is None else t
    out = None
    for m in _NUMBERS.finditer(spec):
        for pos, part in enumerate(m.group(2).split(",")):
            if part != "{%s}" % hole:
                continue
            name = m.group(1)
            if name.startswith("$"):
                rec = t.get(name[1:])
                got = least(rec["spec"], rec["holes"][pos]["hole"], t) if (rec and pos < len(rec["holes"])) else None
            else:
                ps = I.PARAMS.get(name, ())
                got = ps[pos][2] if pos < len(ps) else None
            if got is not None:
                out = got if out is None else max(out, got)
    return out


def served(path=None):
    """{key: its record for the page}: `spec` with %d for a line with one open number (the page's fill), else as stored; `usual` and `least`
    that number's; `line` the definition as stored; `holes` each with its least; `measures` what it measures, read by the rules; `signed` whether it sits on both sides of zero.
    A line that cannot be read says so on its own row: one bad line never takes the page's menus down."""
    import facts as F
    import indicators as I
    import rules as RL
    t = table(path)
    out = {}
    for k, r in t.items():
        holes = [dict(h, least=least(r["spec"], h["hole"], t)) for h in r["holes"]]
        one = holes[0] if len(holes) == 1 else None
        fill = None if not one else ("$" + k + ":%d" if r["spec"].count("{%s}" % one["hole"]) > 1 else r["spec"].replace("{%s}" % one["hole"], "%d"))   # one number in two places: the page fills it by name, the server keeps it one
        row = {"spec": fill or r["spec"], "words": r["words"], "usual": one["usual"] if one else None,
               "least": one["least"] if one else None, "line": r["spec"], "holes": holes, "shipped": bool(r.get("shipped")), "measures": None, "signed": None, "each": False, "others": False, "says": None}
        try:
            line = I.resolve(usual(k, t), t)
            row["measures"], row["signed"] = (RL.measures(line) or [None])[0], F.signed(line)
            row["says"] = I.made_of(line)                               # A PRESET SHOWS ITS WORDS: what the line is made of, in the language's words
            row["each"] = I.is_each(line)                              # a line for every member of a group: drawn on a group's chart, never a tile's measure or a name's line
            row["others"] = row["each"] and "othersgeo" in I._names_in(I.split_of(I.split_source(line)[0])[1])   # it divides by the others: offered where the group's members ever stand beside one another
        except ValueError as ex:
            row.update(_said.refused(str(ex)))
        out[k] = row
    return out


_PATTERNS = Memo(4096)                                            # a saved line's spec -> (its pattern written out, compiled - None: a hole twice): a fact of the spec alone, made once


def _pattern(spec):
    """A SAVED LINE'S SPEC AS THE PATTERN ITS LINES WRITTEN OUT MATCH: its text, each hole a number - made once a spec (every word a strategy's
    reads speak asks it of every saved line), None for a definition this reading does not name (a hole twice)."""
    got = _PATTERNS.get(spec)
    if got is None:
        rx = "".join(re.escape(p) if i % 2 == 0 else "(?P<%s>[0-9.]+)" % p for i, p in enumerate(_HOLE.split(spec)))
        try:
            got = (re.compile(rx),)
        except re.error:
            got = (None,)
        _PATTERNS.put(spec, got)
    return got[0]


def _written(core, t):
    """THE SAVED LINE A LINE WRITTEN OUT IS: (its key, its record, its numbers in the holes' order), or None."""
    for k, r in t.items():
        if "$" in r["spec"]:
            continue
        pat = _pattern(r["spec"])
        m = pat.fullmatch(core) if pat is not None else None
        if m:
            return k, r, [m.group(h["hole"]) for h in r["holes"]]
    return None


def words_of(core, t=None):
    """A LINE WRITTEN OUT THAT IS A SAVED LINE WEARS ITS WORDS (the design's step 5, for a refusal): 'sum:21(flow)' -> 'net flow 21'; None when it is none."""
    hit = _written(core, table() if t is None else t)
    return " ".join([hit[1]["words"]] + hit[2]) if hit else None


_TAG = re.compile(r"(?<![%/])~s[^~()]*")                       # where a line lives; a ratio's separator before a machine (~%~sma:50) is not
_MACHINE_OWN = re.compile(r"[a-z][a-z0-9]*:\{[^{}]+\}")           # a machine's own line wears the machine's spec, not a name (the page's fill)
_OVER = re.compile(r"([a-z][a-z0-9]*:[0-9.,]+|g?rank~[^()]*)\((.+)\)")   # a machine, or a rank, over a line


def named_of(spec, t=None):
    """A LINE AS THE MENUS NAME IT NOW (2026-11-04: a saved rule's net flow row opened empty once the chips named their lines): a line written out that is a saved line,
    by its name with its numbers and where it lives ('sum:63(flow)~s/1D' -> '$netflow:63~s/1D'), under a machine too; a machine's own line and any other as it stands. One security and
    size throughout, or it stands."""
    t = table() if t is None else t
    tags = set(_TAG.findall(spec))
    if len(tags) > 1:
        return spec
    tag = tags.pop() if tags else ""
    core = spec.replace(tag, "") if tag else spec
    hit = _written(core, t)
    if hit is not None and not _MACHINE_OWN.fullmatch(hit[1]["spec"]):
        return "$" + hit[0] + (":" + ",".join(hit[2]) if hit[2] else "") + tag
    over = _OVER.fullmatch(core)
    if over:
        inner = named_of(over.group(2), t)
        if inner != over.group(2):
            return over.group(1) + "(" + inner + ")" + tag
    return spec


def _size_it_names(spec):
    """The one candle size a line written out names, on every side; None when it names none or several."""
    sizes = {tag.rsplit("/", 1)[1] for tag in _TAG.findall(spec) if "/" in tag}
    return sizes.pop() if len(sizes) == 1 else None


def in_names(recipe, t=None):
    """A KEPT RECIPE AS THE PAGE READS IT: every line it names (its rows' src and chipSpec, its indicators' spec, their refs) as the menus name it now. The store keeps what was saved; a
    definition renamed or a line named later reaches every recipe, with nothing to migrate. A row's size beside a line that names the same size is the same fact in two places (2026-11-04): the
    page reads the line's; a row saying another stands as it is, so it is seen."""
    t = table() if t is None else t
    if isinstance(recipe, dict):
        two_places = isinstance(recipe.get("chipSpec"), str) and recipe.get("res") is not None and _size_it_names(recipe["chipSpec"]) == recipe["res"]
        return {k: (named_of(v, t) if k in ("spec", "chipSpec", "src") and isinstance(v, str) else {f: named_of(s, t) if isinstance(s, str) else s for f, s in v.items()} if k == "refs" and isinstance(v, dict) else in_names(v, t)) for k, v in recipe.items() if not (two_places and k == "res")}
    if isinstance(recipe, list):
        return [in_names(v, t) for v in recipe]
    return recipe


def _spec_names(x):
    """The saved lines a kept value names, wherever it carries them: a text; a rule's spec (its rows, packed); a grouping's tag (its recipe, packed); any list or map of those."""
    import rules as RL
    import selection as SEL
    if isinstance(x, dict):
        return set().union(*[_spec_names(v) for v in x.values()]) if x else set()
    if isinstance(x, (list, tuple)):
        return set().union(*[_spec_names(v) for v in x]) if x else set()
    if not isinstance(x, str):
        return set()
    out = set(_NAMES.findall(x))
    if x.startswith("rule:"):
        try:
            out |= _spec_names(RL.text_of(x))
        except ValueError:
            pass                                                  # an unreadable rule names nothing that can be found
    for tag in _GROUP_TAG.findall(x):
        try:
            out |= _spec_names(SEL.unpacked(tag))
        except ValueError:
            pass
    return out


def kept_names(path=None):
    """WHO NAMES WHAT, THE ONE READER (2026-11-04: the construction must not be able to hold a name that resolves to nothing): every name kept in every store that can
    carry one, as (the holder in words, what it names): ("line", key) a saved line named inside a spec, ("strategy", name) a mix's sleeve or a book trading a saved strategy, ("mix", name) a book trading a saved mix.
    The stores: the saved lines, the saved strategies, the saved mixes, the books."""
    import books as BK
    import mix as MX
    import saved_strategies as SS
    for k, r in table(path).items():
        for name in _NAMES.findall(r["spec"]):
            yield "the saved line %r" % r["words"], ("line", name)
    for name, recipe in SS.every().items():
        for key in _spec_names(recipe):
            yield "the saved strategy %r" % name, ("line", key)
    for name, m in MX.every().items():
        for sl in m.get("sleeves") or ():
            yield "the mix %r" % name, ("strategy", sl.get("name"))
    for book, rule in BK.book_rules():
        for key in _spec_names(rule):
            yield "the book %r" % book, ("line", key)
        if str(rule).startswith(BK.MIX_RULE):
            yield "the book %r" % book, ("mix", str(rule)[len(BK.MIX_RULE):])
        if str(rule).startswith(BK.SAVED_RULE):
            yield "the book %r" % book, ("strategy", str(rule)[len(BK.SAVED_RULE):])


def named_by(kind, name, path=None):
    """Who names this definition, each once, in words: [] when none does."""
    return sorted({who for who, what in kept_names(path) if what == (kind, name)})


def refuse_if_named(kind, name, words, path=None):
    """A definition something kept names is not deleted: refused in words, each holder by its own name."""
    who = named_by(kind, name, path)
    if who:
        raise ValueError("%s is named by %s: change those first" % (words, ", ".join(who)))


def unknown_names(x, path=None):
    """The saved lines a value names that are not in the store: what a saved strategy may not be saved with."""
    return sorted(_spec_names(x) - set(table(path)))


def _reads(k, key, t, seen=None):
    """Does the line k name `key`, itself or through a line it names?"""
    seen = set() if seen is None else seen
    for name in _NAMES.findall(t[k]["spec"]) if k in t else ():
        if name == key:
            return True
        if name not in seen:
            seen.add(name)
            if _reads(name, key, t, seen):
                return True
    return False


def _value_line(key, t):
    """The line, its usual numbers filled, expands (a name unknown or a cycle refused by name) to a value line of the language."""
    import facts as F
    import indicators as I
    import rank as RK
    spec = I.resolve(usual(key, t), t)
    if I.is_each(spec):                                                # EACH OF A LINE WRITTEN FOR ONE NAME: a line for every member of a group, its line one a member's machine reads
        I.member_machine(I.split_of(I.split_source(spec)[0])[1])
        return
    if not F.value_spec(spec):
        raise ValueError("%s is not a value line (one number per name per candle)" % t[key]["words"])
    base = I.split_source(spec)[0]
    if not RK.is_spec(base):
        I.machine(base)                                                # its numbers stand or are refused by name (indicators.parse_spec)


def _checked(key, record):
    """A definition as a record, its own shape alone; nothing in it is taken on trust that the store can derive."""
    if not isinstance(record, dict) or set(record) != {"spec", "words", "holes"}:
        raise ValueError("a saved line is {spec, words, holes}: %r" % (record,))
    spec, words, holes = record["spec"], record["words"], record["holes"]
    if not isinstance(spec, str) or not spec or len(spec) > 400 or spec != spec.strip():
        raise ValueError("a saved line's spec is a line of the language: %r" % (spec,))
    if not isinstance(words, str) or not words.strip() or len(words) > 80:
        raise ValueError("a saved line is named in words: 1 to 80 characters (got %r)" % (words,))
    if not isinstance(holes, list):
        raise ValueError("a saved line's open numbers are a list: %r" % (holes,))
    names = []
    for h in holes:
        if not isinstance(h, dict) or set(h) != {"hole", "words", "usual"} or not isinstance(h["hole"], str) or not _KEY.match(h["hole"]):
            raise ValueError("an open number is {hole, words, usual}: %r" % (h,))
        if not isinstance(h["words"], str) or not h["words"].strip():
            raise ValueError("an open number says what it is in words: %r" % (h,))
        if isinstance(h["usual"], bool) or not isinstance(h["usual"], (int, float)):
            raise ValueError("an open number's usual value is a number: %r" % (h,))
        names.append(h["hole"])
    if len(set(names)) != len(names):
        raise ValueError("%s names one open number twice: %s" % (words, names))
    inspec = _HOLE.findall(spec)
    if set(inspec) != set(names):
        raise ValueError("%s: its spec's open numbers (%s) are its list's (%s)" % (words, ", ".join(sorted(set(inspec))) or "none", ", ".join(names) or "none"))
    placed = sum(1 for m in _NUMBERS.finditer(spec) for part in m.group(2).split(",") if _HOLE.fullmatch(part))
    if placed != len(inspec):
        raise ValueError("%s: an open number is one of a machine's numbers, whole: %s" % (words, spec))
    fixed = [part for m in _NUMBERS.finditer(spec) for part in m.group(2).split(",") if part.strip() and not _HOLE.fullmatch(part.strip())]
    if fixed:                                                                     # EVERY NUMBER OF A PRESET IS A FIELD: its usual value is the hole's, never a number written into it
        raise ValueError("%s fixes %s: every number of a saved line is a field with its usual value" % (words.strip(), ", ".join(fixed)))
    import rules as RL
    if RL.klass(spec) != "preset":                                                # A SAVED LINE IS A PRESET: something in it is chosen, or it is the entry it spells (no entry twice)
        raise ValueError("%s chooses nothing: %s is the %s itself, already in the menu" % (words.strip(), spec, RL.klass(spec)))
    return {"spec": _written_def(spec), "words": words.strip(), "holes": [dict(h) for h in holes]}


def _written_def(spec):
    """A DEFINITION AS THE WRITER WRITES IT (THE WRITER WRITES EVERY FACT ONE WAY): its line written one way (indicators.written), its open numbers
    kept - each a whole number while it is written (whole numbers are written as themselves), then its name again."""
    import indicators as I
    names = sorted(set(_HOLE.findall(spec)))
    marks = {h: str(9000000011 + k * 1000003) for k, h in enumerate(names)}        # whole numbers no definition holds
    out = I.written(_HOLE.sub(lambda m: marks[m.group(1)], spec))
    for h, v in marks.items():
        out = out.replace(v, "{" + h + "}")
    return out


def _write(p, store):
    fileio.write_json(p, store, indent=1)


def _measure_with_code(key):
    import derivations as D
    return key in D._METRICS or key in D._WHOLE


def save(key, record, path=None, seed=None):
    """A save under a shipped key is an edit of that definition; a new line may not take a shipped key's name (it was deleted: the name stays
    the program's), a measure's with code of its own, or another line's words. Every line that names it must still read. -> every()."""
    if not isinstance(key, str) or not _KEY.match(key):
        raise ValueError("a saved line's key is a letter, then letters, digits or _ (at most 40): %r" % (key,))
    p = _path(path)
    rec = _checked(key, record)
    sd = _seed(seed)
    with fileio.folder_lock(p):
        store = _store(p, seed)
        lines = store["lines"]
        new = key not in lines
        if new and key in sd:
            raise ValueError("%r is the name of a line the program ships (%s), which you removed: a new line takes another name" % (key, sd[key]["words"]))
        if new and _measure_with_code(key):
            raise ValueError("%r is a measure with code of its own: a new line takes another name" % key)
        twin = next((k for k, r in lines.items() if k != key and r["words"].casefold() == rec["words"].casefold()), None)
        if twin is not None:
            raise ValueError("%r already names a line (%s): one word, one definition" % (rec["words"], twin))
        if key in sd:
            rec["shipped"] = rec["edited"] = True
        t = {**lines, key: rec}
        _value_line(key, t)
        for k in t:
            if k != key and _reads(k, key, t):
                _value_line(k, t)
        _write(p, {"lines": {**store["own"], key: rec}, "removed": store["removed"]})
    return every(path)


def delete(key, path=None, seed=None):
    """A line anything kept names is refused, each holder by its own name (kept_names: the construction holds no name that resolves to nothing); a shipped one is remembered as removed,
    so it stays out. -> every()."""
    p = _path(path)
    sd = _seed(seed)
    with fileio.folder_lock(p):
        store = _store(p, seed)
        lines = store["lines"]
        if key not in lines:
            raise ValueError("no saved line named %r" % (key,))
        refuse_if_named("line", key, lines[key]["words"], p)
        _write(p, {"lines": {k: r for k, r in store["own"].items() if k != key}, "removed": store["removed"] + ([key] if key in sd else [])})
    return every(path)


def _selftest():
    import json
    import tempfile
    import facts as F
    import indicators as I
    import rank as RK
    import rules as RL
    fails = []

    def chk(name, cond, note=""):
        print(("PASS  " if cond else "FAIL  ") + name + ("" if cond else "  " + str(note)))
        if not cond:
            fails.append(name)
    t_n = {"netflow": {"spec": "sum:{n}(flow)", "words": "net flow", "holes": [{"hole": "n", "words": "n", "usual": 21}]}, "return": {"spec": "ret:{n}", "words": "return", "holes": [{"hole": "n", "words": "n", "usual": 21}]},
           "smadist": {"spec": "close~%~sma:{n}", "words": "distance", "holes": [{"hole": "n", "words": "n", "usual": 50}]}, "fixed": {"spec": "sum:5(flow)", "words": "five", "holes": []}, "named": {"spec": "$netflow:3", "words": "by name", "holes": []}}
    named_cases = [("sum:63(flow)~s/1D", "$netflow:63~s/1D"), ("sum:63(flow)~sSPY@2018-01-02/1D", "$netflow:63~sSPY@2018-01-02/1D"), ("sum:63(flow)", "$netflow:63"), ("sma:5(sum:63(flow))~s/1D", "sma:5($netflow:63)~s/1D"), ("ret:21~s/1D", "ret:21~s/1D"), ("sma:50~s/1D", "sma:50~s/1D"),
                   ("close~s/1D~%~sma:50~s/1D", "$smadist:50~s/1D"), ("close~sA/1D~%~sma:50~sB/1D", "close~sA/1D~%~sma:50~sB/1D"), ("sum:5(flow)", "$netflow:5"), ("$netflow:63~s/1D", "$netflow:63~s/1D"), ("rule:abc", "rule:abc")]
    got_n = [named_of(a, t_n) for a, _b in named_cases]
    chk("A LINE AS THE MENUS NAME IT: a line written out that is a saved line by its name, its numbers and where it lives, under a machine too, a distance on both sides; a machine's own line, another line, a line reading two places and a name as they stand",
        got_n == [b for _a, b in named_cases], list(zip(got_n, [b for _a, b in named_cases])))
    rec_n = {"spec": "rule:abc", "indicators": [{"spec": "sum:63(flow)~s/1D", "def": {"key": "netflow", "period": 63, "refs": {"ofId": "sum:63(flow)~s/1D"}}}], "rule": {"buy": [{"while": [{"src": "sum:63(flow)~sS/1D", "chipSpec": "sum:63(flow)~s/1D", "what": "above", "obj": {"src": "sma:5(sum:63(flow))~s/1D", "chipSpec": "sma:5(sum:63(flow))~s/1D"}}]}]}}
    in_n = in_names(rec_n, t_n)
    chk("A KEPT RECIPE AS THE PAGE READS IT: its rows, their objects, its indicators and their refs in today's names; what it was saved with stands in the store",
        in_n["indicators"][0]["spec"] == "$netflow:63~s/1D" and in_n["indicators"][0]["def"]["refs"]["ofId"] == "$netflow:63~s/1D" and in_n["rule"]["buy"][0]["while"][0]["src"] == "$netflow:63~sS/1D" and in_n["rule"]["buy"][0]["while"][0]["obj"]["chipSpec"] == "sma:5($netflow:63)~s/1D"
        and in_n["spec"] == "rule:abc" and rec_n["indicators"][0]["spec"] == "sum:63(flow)~s/1D", in_n)

    def refused(fn):
        try:
            fn()
        except ValueError as ex:
            return str(ex)
        return None
    home = Path(tempfile.mkdtemp(prefix="orchard-lines-"))
    seed_was, path_was = globals()["SEED"], globals()["PATH"]

    # ---- the seed: today's four, with the numbers the old table stated ----
    old = {"dollarvol": ("sma:%d(dollars)", "average dollar volume", 21, 1), "smadist": ("close~%~sma:%d", "distance to SMA", 50, 1), "netflow": ("sum:%d(flow)", "net flow", 21, 1)}
    S = _seed()
    chk("THE SEED: the presets the program ships, each flagged shipped; none is an indicator itself (a return is ret, CMF is cmf, nothing chosen: no copy of either), the average dollar volume an SMA over the dollar volume", list(S) == ["dollarvol", "smadist", "netflow", "vwapdist", "mom121", "volregime", "others"] and all(S[k]["shipped"] is True for k in S) and all(RL.klass(S[k]["spec"]) == "preset" for k in S), list(S))
    seed_said = {k: refused(lambda k=k: _checked(k, {f: S[k][f] for f in ("spec", "words", "holes")})) for k in S}
    chk("EVERY NUMBER OF A PRESET IS A FIELD: every shipped line passes the store's own check - no number written into it, each a field with its usual value (12-1 momentum its length and how far back it ends, vol regime its two spreads and the step of a return)",
        not any(seed_said.values()) and {h["hole"]: h["usual"] for h in S["mom121"]["holes"]} == {"n": 231, "skip": 21} and {h["hole"]: h["usual"] for h in S["volregime"]["holes"]} == {"short": 21, "long": 252, "step": 1}, seed_said)
    lang_ = served(home / "none" / "lines.json")
    chk("THE PAGE'S TABLE HOLDS WHAT IT CAN FILL: one open number, one repeated by name; a preset with several numbers serves each as a field with its usual value",
        lang_["vwapdist"]["spec"] == "$vwapdist:%d" and I.resolve(lang_["vwapdist"]["spec"].replace("%d", "21")) == "close~%~(sum:21(dollars)~/~sum:21(volume))" and [h["hole"] for h in lang_["mom121"]["holes"]] == ["n", "skip"] and [h["hole"] for h in lang_["volregime"]["holes"]] == ["short", "long", "step"] and "mom121" in served(home / "none" / "lines.json")
        and I.resolve(usual("mom121", S)) == "ret:231(lag:21)" and I.resolve(usual("volregime", S)) == "std:21(ret:1)~/~std:252(ret:1)" and I.reach(usual("mom121", S)) == 253 and I.reach(usual("volregime", S)) == 253 and I.reach("$vwapdist:21") == 21, lang_)
    p0 = home / "none" / "lines.json"
    srv = served(p0)
    chk("THE PAGE'S TABLE IS UNCHANGED: spec (%d the number), words, usual and least as the old table's, what it measures as /machines said; no store yet reads the seed",
        all((srv[k]["spec"], srv[k]["words"], srv[k]["usual"], srv[k]["least"]) == old[k] for k in old) and list(srv)[:3] == list(old)
        and srv["netflow"]["signed"] is True and srv["smadist"]["signed"] is True and srv["dollarvol"]["signed"] is False
        and all(srv[k]["measures"] == (RL.measures(old[k][0].replace("%d", "2")) or [None])[0] for k in old) and not p0.exists(), srv)
    chk("the three expand to today's specs, through the one resolver",
        [I.resolve(usual(k, S)) for k in old] == ["sma:21(dollars)", "close~%~sma:50", "sum:21(flow)"] and I.resolve("$netflow:63") == "sum:63(flow)", [I.resolve(usual(k, S)) for k in old])

    # ---- every primitive reads through the resolver: a name reads as what it expands to ----
    TAG = "~s/1D"

    def alike(fn, a, b):
        """The name and its expansion: one answer, or one refusal."""
        try:
            want = fn(b)
        except ValueError as ex:
            return refused(lambda: fn(a)) == str(ex)
        return fn(a) == want
    pairs = [("$netflow:21", "sum:21(flow)"), ("$smadist:50", "close~%~sma:50"), ("$netflow:5~d", "sum:5(flow)~d"), ("sma:20($netflow:5)", "sma:20(sum:5(flow))"),
             ("rank~usp500($dollarvol:50)", "rank~usp500(sma:50(dollars))"), ("$smadist:50" + TAG, "close" + TAG + "~%~sma:50" + TAG), ("$netflow:21" + TAG, "sum:21(flow)" + TAG), ("$dollarvol:21", "sma:21(dollars)")]
    chk("the name and what it expands to read alike through every primitive: its name, separator, ratio, source, change, source line, costs, machine, value line, signedness; the rules' words, what it measures and how a group takes it",
        all(I.resolve(a) == b and all(alike(fn, a, b) for fn in (I.spec_name, I.ratio_sep, I.split_ratio, I.split_source, I.split_deriv, I.split_of, I.split_costs, F.value_spec, F.signed, RL.family, RL.measures)) for a, b in pairs)
        and I.parse_spec("$netflow:21") == I.parse_spec("sum:21(flow)") and RL.group_take("$netflow:21") == "sum" and RL.group_take("$smadist:50") == "line"
        and RK.split("rank~usp500($dollarvol:50)") == ("sp500", "sma:50(dollars)") and RK.is_spec("rank~usp500($dollarvol:50)"), [(a, I.resolve(a)) for a, _b in pairs])
    m_, kind_, fan_ = I.line_machine("$smadist:2")
    m2, kind2, _f2 = I.line_machine("close~%~sma:2")
    bars = [{"c": c_} for c_ in (10.0, 12.0, 14.0)]
    chk("the machine of a name steps as the machine of its expansion", [I._feed(m_, kind_, b_)[fan_] for b_ in bars] == [I._feed(m2, kind2, b_)[_f2] for b_ in bars] and fan_ == I.LINE and I.line_values("$smadist:2", [10.0, 12.0, 14.0]) == I.line_values("close~%~sma:2", [10.0, 12.0, 14.0]))
    chk("A TAG AFTER A NAME GOES ON EACH SIDE WHEN IT EXPANDS TO A RATIO (d4cddfc: the tag after the literal ratio is refused, the two sides read two sizes): both sides read that size; under a machine over it too; after it with a change kept the whole line's",
        I.split_source("$smadist:50" + TAG) == ("close~%~sma:50", None, "1D") and refused(lambda: I.split_source("close~%~sma:50" + TAG)) is not None
        and I.resolve("sma:20($smadist:50)" + TAG) == "sma:20(close~%~sma:50)" + TAG and I.split_source("sma:20($smadist:50)" + TAG) == ("sma:20(close~%~sma:50)", None, "1D")
        and I.resolve("$smadist:50~d" + TAG) == "close" + TAG + "~%~sma:50" + TAG + "~d" and I.resolve("$smadist:50" + TAG + "~d") == "close" + TAG + "~%~sma:50" + TAG + "~d"
        and I.resolve("rank~l($smadist:50" + TAG + ")" + TAG) == "rank~l(close" + TAG + "~%~sma:50" + TAG + ")" + TAG, I.resolve("sma:20($smadist:50)" + TAG))
    chk("a side of a ratio named by each, each tagged; a tag inside a rank's parentheses stays there, the fact's own (never the ratio inside it)",
        I.resolve("$netflow:5" + TAG + "~/~$dollarvol:5" + TAG) == "sum:5(flow)" + TAG + "~/~sma:5(dollars)" + TAG and I.resolve("rank~usp500($smadist:50)" + TAG) == "rank~usp500(close~%~sma:50)" + TAG)
    chk("a spec with no name, and a malformed name: the first as it stands, the second refused by the words of the language",
        I.resolve("sum:21(flow)") == "sum:21(flow)" and I.resolve(None) is None and refused(lambda: I.resolve("$Bad")) is not None and refused(lambda: I.spec_name("$nosuch")) is not None)

    chk("A SAVED LINE AS ONE SIDE OF A RATIO: a saved line that is a ratio keeps its own two lines in parentheses, tagged on all its sides; alone it needs none; a line over it reads it whole",
        I.resolve("$smadist:50~/~close") == "(close~%~sma:50)~/~close" and I.resolve("close~/~$smadist:50") == "close~/~(close~%~sma:50)" and I.resolve("$smadist:50") == "close~%~sma:50"
        and I.resolve("sma:5($smadist:50)") == "sma:5(close~%~sma:50)" and I.resolve("$smadist:50" + TAG + "~/~close" + TAG) == "(close" + TAG + "~%~sma:50" + TAG + ")~/~close" + TAG
        and I.resolve("$smadist:50~d~/~close") == "(close~%~sma:50)~d~/~close" and I.split_ratio("$smadist:50~/~close") == ([], "(close~%~sma:50)", "close") and I.ratio_sep("$smadist:50~/~close") == I.RATIO_SEP,
        I.resolve("$smadist:50~/~close"))
    m3, k3, _f3 = I.line_machine("$smadist:2~/~sma:2")
    m3a, k3a, _x3a = I.line_machine("close~%~sma:2")
    m3b, k3b, _x3b = I.line_machine("sma:2")
    bars3 = [{"c": c_} for c_ in (10.0, 12.0, 14.0, 13.0)]
    want3 = [I.two_lines(I._feed(m3a, k3a, b_)[_x3a], I._feed(m3b, k3b, b_)[_x3b]) for b_ in bars3]
    chk("... and its machine steps as those two lines divided: a ratio of a distance and an average", [I._feed(m3, k3, b_)[_f3] for b_ in bars3] == want3 and want3[-1] is not None, want3)
    keep_store = globals()["PATH"]
    globals()["PATH"] = home / "tag.json"
    try:
        (home / "tag.json").write_text(json.dumps({"lines": {"rel": {"spec": "close~/~close~sSPY@2018-01-02", "words": "relative", "holes": []}, "inweek": {"spec": "sma:{n}~s/1W", "words": "weekly", "holes": [{"hole": "n", "words": "candles", "usual": 5}]}}, "removed": []}), encoding="utf-8")
        chk("A TAG AFTER A SAVED LINE THAT NAMES ITS SECURITY: its side stays there and takes the candle size; a line at another size refuses it, one line one size, in words",
            I.resolve("$rel" + TAG) == "close" + TAG + "~/~close~sSPY@2018-01-02/1D" and I.split_source("$rel" + TAG) == ("close~/~close", None, "1D") and I.securities("$rel") == {None, "SPY@2018-01-02"}
            and "~" not in (refused(lambda: I.resolve("$inweek:5" + TAG)) or "~"), I.resolve("$rel" + TAG))
    finally:
        globals()["PATH"] = keep_store
    chk("A LINE WRITTEN OUT WEARS THE SAVED LINE'S WORDS; a refusal says them, never the spec", I.spoken("sum:21(flow)") == "net flow 21" and I.spoken("$smadist:50" + TAG) == "distance to SMA 50 at 1 day candles" and "~" not in I.spoken("$smadist:50" + TAG),
        I.spoken("$smadist:50" + TAG))

    # ---- the chart's door: answered under the words it was asked by ----
    calls = []
    lines_at_was = I._lines_at
    def fake(specs, *a):
        calls.append(list(specs))
        return {"n": 1, "cols": {s_: [1.0] for s_ in specs}, "marks": {}, "vlines": {}, "rects": {}, "ghosts": {}, "meta": {}, "shades": {}, "rays": {}, "ribbon": {}, "events": {}, "stretches": {}, "members": []}
    I._lines_at = fake
    try:
        got = I.indicators(["$netflow:21", "sum:21(flow)", "$smadist:5", "$nosuch:3"], ticker="X")
    finally:
        I._lines_at = lines_at_was
    chk("THE CHART'S DOOR: a name is computed as what it expands to, once beside the same line written out; each is answered under the words that asked, its expansion left out unless asked; a name unknown says so on its own chip, the others drawn",
        calls == [["sum:21(flow)", "close~%~sma:5"]] and set(got["cols"]) == {"$netflow:21", "sum:21(flow)", "$smadist:5"} and "no saved line" in got["meta"]["$nosuch:3"]["error"], (calls, got))
    out_ = I._as_asked({"cols": {"macd:1,2,3:hist": [1], "macd:1,2,3~d": [2]}, "marks": {"macd:1,2,3": []}, "vlines": {}, "rects": {}, "ghosts": {}, "meta": {"macd:1,2,3": {"a": 1}}, "shades": {}, "rays": {}, "ribbon": {}, "events": {}, "stretches": {}}, {"$m": "macd:1,2,3"}, {})
    chk("a line's columns and marks follow the name; another line that begins with its text is no column of it", set(out_["cols"]) == {"$m:hist", "macd:1,2,3~d"} and "$m" in out_["marks"] and out_["meta"] == {"$m": {"a": 1}}, out_)

    # ---- a rule names lines as lines do ----
    plain = RL.encode({"buy": [{"exec": "next_open", "while": [{"src": "close", "what": "above", "obj": {"num": 0}}]}], "sell": [{"exec": "next_open", "while": [{"src": "close", "what": "below", "obj": {"num": 0}}]}]})
    row = lambda src: {"buy": [{"exec": "next_open", "while": [{"src": src, "what": "above", "obj": {"src": src, "offset": -1}}]}], "sell": [{"exec": "next_open", "while": [{"src": src, "what": "below", "obj": {"src": src, "offset": -1}}]}]}
    named, written = RL.encode(row("$smadist:50" + TAG)), RL.encode(row("close" + TAG + "~%~sma:50" + TAG))
    chk("A RULE'S SPEC: one that names no saved line is its own string; one that does is the string of its expansion, its costs after it, so it finds the same runs as that line written out; decode hands the engine its expansion",
        I.resolve(plain) == plain and I.resolve(plain + "~c0.005/1/100/0") == plain + "~c0.005/1/100/0" and I.resolve(named) == written and I.resolve(named + "~c0.005/1/100/0") == written + "~c0.005/1/100/0"
        and RL.decode(named) == RL.decode(written) and "$" not in str(RL.decode(named)), (I.resolve(named), written))

    # ---- a grouping's recipe, packed inside its tag ----
    import groups as GR
    bk = {"g": "basket", "set": "sp500", "line": "$dollarvol:50", "res": "1D", "per": 20}
    plain_tag = GR.tag(dict(bk, line="sma:50(dollars)"))
    named_tag = "~g" + __import__("selection").packed(bk)
    other = GR.tag({"g": "cluster", "set": "sp500", "window": 3, "res": "1D"})
    top = lambda src: {"buy": [{"exec": "next_open", "while": [{"src": src, "what": "top", "obj": {"num": 5}}]}], "sell": [{"exec": "next_open", "while": [{"src": src, "what": "nottop", "obj": {"num": 5}}]}]}
    chk("A BASKET'S LINE NAMES A SAVED LINE: checked it reads the expansion, so one table for the name and the line written out; a spec carrying its tag resolves to the written tag, by the one resolver and in a rule's rows; another grouping's tag stands as it was",
        GR.check(bk)["line"] == "sma:50(dollars)" and GR.tag(bk) == plain_tag and I.resolve("rank" + named_tag + "(ret:21)") == "rank" + plain_tag + "(ret:21)"
        and I.resolve("rank" + other + "(ret:21)") == "rank" + other + "(ret:21)"
        and I.resolve(RL.encode(top("rank" + named_tag + "(ret:21)" + TAG))) == RL.encode(top("rank" + plain_tag + "(ret:21)" + TAG)) and RL.decode(RL.encode(top("rank" + named_tag + "(ret:21)" + TAG))) == RL.decode(RL.encode(top("rank" + plain_tag + "(ret:21)" + TAG)))
        and I.resolve(RL.encode(top("rank" + other + "(ret:21)" + TAG))) == RL.encode(top("rank" + other + "(ret:21)" + TAG)), (I.resolve("rank" + named_tag + "(ret:21)"), plain_tag))

    # ---- who names what: one reader over every store that can carry a name ----
    import books as BK
    import mix as MX
    import paths as PT
    import saved_strategies as SS
    who_home = home / "who"
    (who_home / "books").mkdir(parents=True)
    pl_ = who_home / "lines.json"
    Hh = lambda spec, words: {"spec": spec, "words": words, "holes": [{"hole": "n", "words": "candles", "usual": 5}]}
    pl_.write_text(json.dumps({"lines": {"flowy": dict(Hh("sum:{n}(flow)", "flowy")), "over": dict(Hh("$flowy:{n}~/~close", "over")), "free": dict(Hh("ret:{n}(open)", "free")), "bk": dict(Hh("ret:{n}(open)", "bk")), "tagged": dict(Hh("ret:{n}(open)", "tagged"))}, "removed": []}), encoding="utf-8")
    row_ = lambda s: {"exec": "next_open", "while": [{"src": s, "what": "above", "obj": {"num": 0}}]}
    named_rule = {"buy": [row_("$flowy:21~s/1D")], "sell": [row_("$flowy:21~s/1D")]}
    packed_rule = RL.encode({"buy": [row_("$tagged:3")], "sell": [row_("$tagged:3")]})
    (who_home / "strategies.json").write_text(json.dumps({"leader": {"rule": named_rule, "spec": RL.encode(named_rule)}, "packed": {"rule": {"buy": [], "sell": []}, "spec": packed_rule}, "plain": {"rule": {"buy": [], "sell": []}, "spec": "rule:x"}}), encoding="utf-8")
    (who_home / "mixes.json").write_text(json.dumps({"the mix": {"sleeves": [{"name": "leader", "allocation": 1.0}], "reset": "never", "borrowing": 0}}), encoding="utf-8")
    (who_home / "books" / "b1.json").write_text(json.dumps({"name": "b1", "rule": "mix:the mix", "capital": 1, "mode": "paper"}), encoding="utf-8")
    (who_home / "books" / "b2.json").write_text(json.dumps({"name": "b2", "rule": RL.encode({"buy": [row_("$bk:3")], "sell": [row_("$bk:3")]})}), encoding="utf-8")
    (who_home / "books" / "b3.json").write_text(json.dumps({"name": "b3", "rule": "saved:packed"}), encoding="utf-8")
    keep = globals()["PATH"], SS.PATH, PT.MIXES, PT.BOOKS
    globals()["PATH"], SS.PATH, PT.MIXES, PT.BOOKS = pl_, who_home / "strategies.json", who_home / "mixes.json", who_home / "books"
    try:
        said_l = refused(lambda: delete("flowy"))
        chk("WHO NAMES WHAT: a saved line named by a saved line and a saved strategy is not deleted; the refusal names each, by its own name", said_l is not None and "the saved line 'over'" in said_l and "the saved strategy 'leader'" in said_l and holds("flowy"), said_l)
        chk("... a name packed in a rule's spec is found; a book's rule too", "the saved strategy 'packed'" in (refused(lambda: delete("tagged")) or "") and "the book 'b2'" in (refused(lambda: delete("bk")) or ""))
        said_s = refused(lambda: SS.delete("leader"))
        chk("ONE RULE FOR EVERY DEFINITION: a saved strategy a mix's sleeve names is refused, by the mix's name; one no mix names goes", said_s is not None and "the mix 'the mix'" in said_s and "plain" not in str(SS.delete("plain")) and "leader" in SS.every(), said_s)
        said_b = refused(lambda: SS.delete("packed"))
        chk("... a saved strategy a book trades (saved:<name>) is refused at its delete, by the book's name", said_b is not None and "the book 'b3'" in said_b and "packed" in SS.every(), said_b)
        said_m = refused(lambda: MX.delete("the mix"))
        said_r = refused(lambda: MX.rename("the mix", "another", MX.every()["the mix"]))
        chk("... a saved mix a book trades is refused at its delete and at its rename, by the book's name", said_m is not None and "the book 'b1'" in said_m and said_r is not None and "the book 'b1'" in said_r and "the mix" in MX.every(), (said_m, said_r))
        delete("free")
        chk("a definition nothing names is deleted", not holds("free"))
        ghost = {"buy": [row_("$nosuch:3")], "sell": [row_("$nosuch:3")]}
        said_u = refused(lambda: SS.save("ghost", {"rule": ghost, "spec": RL.encode(ghost)}))
        chk("A SAVED STRATEGY MAY NOT NAME A LINE THAT DOES NOT EXIST: refused at its save, by the line's name", said_u is not None and "nosuch" in said_u and "ghost" not in SS.every(), said_u)
    finally:
        globals()["PATH"], SS.PATH, PT.MIXES, PT.BOOKS = keep

    seedf, p = home / "seed.json", home / "store" / "lines.json"
    A = {"spec": "sum:{n}(flow)", "words": "a", "holes": [{"hole": "n", "words": "candles", "usual": 21}], "shipped": True}
    B = {"spec": "ret:{n}(open)", "words": "b", "holes": [{"hole": "n", "words": "candles", "usual": 5}], "shipped": True}
    seedf.write_text(json.dumps({"a": A}), encoding="utf-8")
    globals()["SEED"] = seedf
    chk("NO STORE: the lines are what the running program ships, and nothing is written", every(p) == {"a": A} and removed(p) == [] and not p.exists(), every(p))
    edited = {"spec": "sum:{n}(dollars)", "words": "a", "holes": [{"hole": "n", "words": "candles", "usual": 3}]}
    save("a", edited, p)
    own = dict(edited, shipped=True, edited=True)
    chk("a save under a shipped key is an edit of that definition: still shipped and now the person's, whatever the body said; the store holds the person's alone", every(p)["a"] == own and json.loads(p.read_text(encoding="utf-8")) == {"lines": {"a": own}, "removed": []}, p.read_text(encoding="utf-8"))
    written = p.stat().st_mtime_ns
    seedf.write_text(json.dumps({"a": A, "b": B}), encoding="utf-8")
    chk("the program's next line is there at once, with no write; an edit stands", every(p) == {"a": own, "b": B} and p.stat().st_mtime_ns == written, every(p))
    B2 = dict(B, spec="ret:{n}(open)~d")
    seedf.write_text(json.dumps({"a": dict(A, spec="sum:{n}(volume)"), "b": B2}), encoding="utf-8")
    chk("A SHIPPED LINE NOT EDITED IS THE RUNNING PROGRAM'S: its new definition is there with the code that ships it, with no write; an edited line passes it by", every(p) == {"a": own, "b": B2} and p.stat().st_mtime_ns == written, every(p))
    other = home / "seed_other_checkout.json"
    other.write_text(json.dumps({"a": A, "b": B}), encoding="utf-8")
    chk("TWO CHECKOUTS ON ONE STORE: each reads its own program's lines over the person's, so neither can move what the other's lines mean (a dev restart once rewrote live's dollar volume)", every(p, other)["b"] == B and every(p)["b"] == B2 and every(p, other)["a"] == own == every(p)["a"], (every(p, other), every(p)))
    seedf.write_text(json.dumps({"a": A, "b": B}), encoding="utf-8")
    delete("b", p)
    chk("a shipped key that was deleted is remembered and stays out, whatever the program ships", list(every(p)) == ["a"] and removed(p) == ["b"], (every(p), removed(p)))
    NEW = {"spec": "ret:{n}(open)", "words": "my return", "holes": [{"hole": "n", "words": "candles", "usual": 9}]}
    said = refused(lambda: save("b", NEW, p))
    chk("a new line may not take a shipped key's name, deleted or not", said is not None and "ships" in said, said)
    save("mine", NEW, p)
    delete("mine", p)
    chk("a line of the person's own goes when it is deleted, and is not remembered", "mine" not in every(p) and removed(p) == ["b"], removed(p))
    save("spelled", {"spec": "( close )~%~sma:{n}(rsi:{m})", "words": "spelled another way", "holes": [{"hole": "n", "words": "candles", "usual": 9}, {"hole": "m", "words": "candles", "usual": 2}]}, p)
    chk("THE WRITER WRITES EVERY FACT ONE WAY - a saved line's: a definition sent in another spelling is kept as the writer writes it, its open number kept",
        every(p)["spelled"]["spec"] == "close~%~sma:{n}(rsi:{m})", every(p)["spelled"]["spec"])
    delete("spelled", p)

    # ---- the store's rules, through the resolver on a hand store ----
    globals()["PATH"], globals()["SEED"] = home / "hand.json", seedf
    try:
        H = lambda spec, words, *hs: {"spec": spec, "words": words, "holes": [{"hole": h, "words": "candles", "usual": u} for h, u in hs]}
        save("flowy", H("sum:{n}(flow)", "flowy", ("n", 21)))
        save("dollary", H("sum:{n}(dollars)", "dollary", ("n", 21)))
        save("cmfish", H("$flowy:{n}~/~$dollary:{n}", "cmfish", ("n", 21)))
        save("smad", H("close~%~sma:{n}", "smad", ("n", 50)))
        save("over", H("sma:{m}($cmfish:{n})", "over", ("m", 5), ("n", 21)))
        save("fixed", H("flow~/~dollars", "fixed"))
        chk("NESTING: a saved line names another, the store keeps the name, the resolver expands all the way: a ratio of two, a machine over that, one hole in two places",
            I.resolve("$cmfish:10") == "sum:10(flow)~/~sum:10(dollars)" and I.resolve("$over:3,10") == "sma:3(sum:10(flow)~/~sum:10(dollars))" and table()["cmfish"]["spec"] == "$flowy:{n}~/~$dollary:{n}",
            (I.resolve("$cmfish:10"), I.resolve("$over:3,10")))
        chk("a fixed line: no number, and a number refused by its words", I.resolve("$fixed") == "flow~/~dollars" and "no number" in (refused(lambda: I.resolve("$fixed:5")) or ""))
        chk("the wrong count of numbers refused by the line's words; a name unknown refused by name",
            "2 numbers" in (refused(lambda: I.resolve("$over:5")) or "") and "1 number" in (refused(lambda: I.resolve("$smad:5,6")) or "") and "no saved line named 'nosuch'" == refused(lambda: I.resolve("$nosuch:5")))
        chk("the least is the machine's: through a saved line it fills, the largest over its places", least("poly:{n}", "n") == 5 and least("$flowy:{n}", "n") == 1 and least("sum:{n}(flow)~/~poly:{n}", "n") == 5 and least("rank~usp500(sma:{n}(dollars))", "n") == 1)
        chk("a number below the machine's least refused by the machine, named or written", "at least" in (refused(lambda: I.machine("$flowy:0")) or "") and "at least" in (refused(lambda: I.machine("sum:0(flow)")) or ""))
        # EACH OF A LINE WRITTEN FOR ONE NAME IS SAVED BY THE SAVED LINES' OWN RULE: a line for every member of a group, its line one a member's machine reads
        save("eachmine", H("each(ema:{n}(close~/~othersgeo))", "each member over the others, its EMA", ("n", 10)))
        save("eachover", H("sma:{n}($eachmine:{n})", "the SMA of that", ("n", 5)))
        said_e = [refused(lambda: save("alone", H("close~/~othersgeo", "the others alone", ))), refused(lambda: save("eachflow", H("each(cmffine:{n})", "each fine CMF", ("n", 20))))]
        sv_e = served()
        chk("EACH OF A LINE WRITTEN FOR ONE NAME IS A SAVED LINE: saved, named by another (a machine over it is the each of the machine), served as each; the others' average alone and an each reading the money flow refused",
            I.resolve("$eachover:5") == "each(sma:5(ema:5(close~/~othersgeo)))" and sv_e["eachmine"]["each"] and sv_e["eachmine"]["others"] and sv_e["eachover"]["each"] and not sv_e["smad"]["each"]
            and said_e[0] is not None and said_e[1] is not None and "money flow" in said_e[1], (I.resolve("$eachover:5"), said_e))
        delete("eachover")
        delete("eachmine")
        # a changed definition reaches what names it: the name stays, the expansion moves
        save("dollary", H("sum:{n}(volume)", "dollary", ("n", 21)))
        chk("A SAVED LINE IS A DEFINITION: its edit changes everything that names it", I.resolve("$cmfish:10") == "sum:10(flow)~/~sum:10(volume)", I.resolve("$cmfish:10"))
        k1 = stamp("flowy")
        save("flowy", H("sum:{n}(dollars)", "flowy", ("n", 21)))
        chk("what a kept value is found by moves with the definition", k1 != stamp("flowy") and stamp("$cmfish:10") == "sum:10(dollars)~/~sum:10(volume)" and stamp("marketcap") == "marketcap", (k1, stamp("flowy")))
        # refusals at the save
        cyc = refused(lambda: save("flowy", H("$cmfish:{n}", "flowy", ("n", 21))))
        chk("A CYCLE IS REFUSED BY NAME, and the store stands as it was", cyc is not None and "names itself" in cyc and "cmfish" in cyc and table()["flowy"]["spec"] == "sum:{n}(dollars)", cyc)
        self_ = refused(lambda: save("selfish", H("$selfish:{n}", "selfish", ("n", 21))))
        chk("a line naming itself refused by name", self_ is not None and "names itself" in self_, self_)
        bad = {"not a value line (several)": H("macd:12,26,{n}", "m", ("n", 9)), "a reader": H("swingsatr:2", "sw"), "unknown": H("$gone:{n}", "g", ("n", 3)), "below the least": H("poly:{n}", "p", ("n", 2)),
               "a hole not stated": H("sum:{n}(flow)", "x"), "a hole unused": H("sum:21(flow)", "x", ("n", 3)), "a hole inside a number": H("sum:2{n}(flow)", "x", ("n", 3))}
        said = {w: refused(lambda r=r: save("newone", r)) for w, r in bad.items()}
        chk("REFUSED AT THE SAVE: a line that draws several, a reader, a name unknown, a usual number below its machine's least, a hole its list and its spec disagree on, a hole inside a number",
            all(said.values()) and not holds("newone"), said)
        chk("one word, one definition: another line's words refused; a measure with code of its own keeps its name; a key the language cannot name refused; a body that claims more than a definition refused",
            "one word" in (refused(lambda: save("twin", H("ret:{n}(open)", "SMAD", ("n", 3)))) or "") and "code of its own" in (refused(lambda: save("beta", H("ret:{n}(open)", "bb", ("n", 3)))) or "")
            and refused(lambda: save("Bad Key", H("ret:{n}(open)", "bb", ("n", 3)))) is not None and refused(lambda: save("claim", dict(H("ret:{n}(open)", "bb", ("n", 3)), shipped=True))) is not None)
        dup_ = [refused(lambda s_=s_: save("dup", H(s_, "dup", ("n", 3)))) for s_ in ("ret:{n}", "cmf:{n}", "sma:{n}")]
        chk("A SAVED LINE IS A PRESET, NO ENTRY TWICE: a spelling that chooses nothing - a head with its numbers and its input open - is the indicator itself, refused in words; one that fills its input is kept",
            all(d_ and "chooses nothing" in d_ for d_ in dup_) and refused(lambda: save("dupok", H("sma:{n}(dollars)", "dupok", ("n", 3)))) is None and not holds("dup"), dup_)
        broke = refused(lambda: save("flowy", H("macd:12,26,{n}", "flowy", ("n", 9))))
        chk("an edit that leaves a line naming it unreadable is refused", broke is not None, broke)
        chk("a line another names is not deleted: refused by the names that read it", "cmfish" in (refused(lambda: delete("flowy")) or "") and holds("flowy"))
        delete("over")
        delete("cmfish")
        delete("flowy")
        chk("deleted when none names it; a new line (not shipped) leaves no removed mark", not holds("flowy") and removed() == [], removed())
        (home / "hand.json").write_text(json.dumps({"lines": {"broken": H("$gone:{n}", "broken", ("n", 3))}, "removed": []}), encoding="utf-8")
        chk("a line that cannot be read says so on its own row of what is served: the page's menus stand", "gone" in (served().get("broken") or {}).get("error", ""), served())
    finally:
        globals()["PATH"], globals()["SEED"] = path_was, seed_was
    print("RESULT:", "ALL PASS" if not fails else "%d FAIL" % len(fails))
    return not fails


if __name__ == "__main__":
    import lines as _this                                            # the one module the resolver reads (this file run as a script is another instance of it)
    sys.exit(0 if _this._selftest() else 1)
