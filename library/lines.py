"""THE SAVED LINES (2026-11-04, the law of 2026-11-03, ONE LANGUAGE: a single definition for every idea, everything else a derivation of
the simplest things or of derivations, never duplicated). A line built once is saved under a name and IS A DEFINITION: change it and
everything that names it changes. One store on the server, one record per name. Inside the language a saved line is named
`$<key>:<numbers>` (indicators.resolve expands it before any parsing); the store keeps names, never expansions, so a line that names
another follows it.

  THE RECORD   {"spec": "sum:{n}(flow)", "words": "net flow", "holes": [{"hole": "n", "words": "candles", "usual": 21}], "shipped": true}
               spec: the line's spec, a fixed number in place, an open one a named hole (one of a machine's numbers, or of a saved line's it
               names); holes: the open numbers, in the order `$key:<numbers>` gives them; a hole's LEAST is the machine's fact, asked of
               indicators.PARAMS and never stored; shipped: the program's own definition (in the seed), derived, never handed in.
  THE STORE    paths.LINES, per machine and untracked like the saved strategies: {"lines": {key: record}, "removed": [a deleted shipped key]}.
  THE SEED     paths.LINES_SEED, tracked: the definitions the program ships. It only seeds: merge() at every server start creates the store
               from it when absent, else adds every seed key the store lacks; an edit of a shipped key stands, a deleted shipped key stays
               deleted. No store yet (a rig, a process before the machine's first start): the store it will be, the seed.
  SAVING       a save under a shipped key is an edit of that definition; a new line may not take a shipped key's name, nor a measure with
               code of its own, nor the words of another line; what is saved, filled with its usual numbers, is a value line
               (facts.value_spec) with no cycle - and so is every line that names it.

  table(path)                {key: record} as it stands (read only)     every(path)    a copy of it     removed(path)
  holds(key, path)           is this name a saved line
  filled(key, numbers, t)    the record's spec with these numbers in its holes
  usual(key, t)              the name with its usual numbers: '$netflow:21'
  over_window(key, n, t)     the name a window of n candles asks: '$netflow:n'
  stamp(name)                what a measure's name reads now, for a key a kept value is found by: a changed definition is another value
  least(spec, hole, t)       the least a hole may hold: the machine's (indicators.PARAMS)
  served(path)               what /machines and /lines serve: the page's {key: {spec (%d the number), words, usual, least}} and more
  merge(path), save(key, record, path), delete(key, path)

Run: python lines.py"""
import copy
import re
import sys
from pathlib import Path

import fileio
from memo import Memo
import paths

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
    got = _parsed(_path(path))
    if got is None:
        return {"lines": _seed(seed), "removed": []}
    if not isinstance(got, dict) or not isinstance(got.get("lines"), dict) or not isinstance(got.get("removed"), list):
        raise ValueError("%s is not a store of saved lines: {lines, removed}" % _path(path))
    return got


def table(path=None):
    return _store(path)["lines"]


def every(path=None):
    return copy.deepcopy(table(path))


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
               "least": one["least"] if one else None, "line": r["spec"], "holes": holes, "shipped": bool(r.get("shipped")), "measures": None, "signed": None}
        try:
            line = I.resolve(usual(k, t), t)
            row["measures"], row["signed"] = (RL.measures(line) or [None])[0], F.signed(line)
        except ValueError as ex:
            row["error"] = str(ex)
        out[k] = row
    return out


def words_of(core, t=None):
    """A LINE WRITTEN OUT THAT IS A SAVED LINE WEARS ITS WORDS (the design's step 5, for a refusal): 'sum:21(flow)' -> 'net flow 21'; None when it is none."""
    t = table() if t is None else t
    for r in t.values():
        if "$" in r["spec"]:
            continue
        rx = "".join(re.escape(p) if i % 2 == 0 else "(?P<%s>[0-9.]+)" % p for i, p in enumerate(_HOLE.split(r["spec"])))
        try:
            m = re.fullmatch(rx, core)
        except re.error:                                          # a hole twice: a definition this reading does not name
            continue
        if m:
            return " ".join([r["words"]] + [m.group(h["hole"]) for h in r["holes"]])
    return None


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
    carry one, as (the holder in words, what it names): ("line", key) a saved line named inside a spec, ("strategy", name) a mix's sleeve, ("mix", name) a book trading a saved mix.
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


def language(path=None):
    """THE PAGE'S TABLE UNTIL ITS MENUS READ THE LINES (the design's step 3): the lines with one open number, the only kind it can fill (a repeated hole by name, see served). GET /lines has every line."""
    return {k: r for k, r in served(path).items() if len(r["holes"]) == 1}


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
    return {"spec": spec, "words": words.strip(), "holes": [dict(h) for h in holes]}


def _write(p, store):
    fileio.write_json(p, store, indent=1)


def _lock(p):
    return fileio.FileLock(p.with_name(p.name + ".lock"))


def merge(path=None, seed=None):
    """AT EVERY SERVER START: the store created from the seed when absent; else every seed key the store lacks added - unless it was deleted. A shipped line not edited follows the
    program (2026-11-04: the call that dollar volume is the average per candle reaches every machine this way); an edit of a shipped key stands, and so does a person's own line. Written only when something changes."""
    p = _path(path)
    sd = _seed(seed)
    with _lock(p):
        have = _parsed(p)
        if have is None:
            _write(p, {"lines": sd, "removed": []})
            return
        store = _store(p)
        def stale(k, r):
            have_ = store["lines"].get(k)
            return have_ is None or (have_.get("shipped") and not have_.get("edited") and have_ != r)
        lacks = {k: r for k, r in sd.items() if k not in store["removed"] and stale(k, r)}
        if lacks:
            _write(p, {"lines": {**store["lines"], **lacks}, "removed": store["removed"]})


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
    with _lock(p):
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
        _write(p, {"lines": t, "removed": store["removed"]})
    return every(path)


def delete(key, path=None, seed=None):
    """A line anything kept names is refused, each holder by its own name (kept_names: the construction holds no name that resolves to nothing); a shipped one is remembered as removed,
    so the next start's merge leaves it out. -> every()."""
    p = _path(path)
    sd = _seed(seed)
    with _lock(p):
        store = _store(p, seed)
        lines = store["lines"]
        if key not in lines:
            raise ValueError("no saved line named %r" % (key,))
        refuse_if_named("line", key, lines[key]["words"], p)
        _write(p, {"lines": {k: r for k, r in lines.items() if k != key}, "removed": store["removed"] + ([key] if key in sd else [])})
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

    def refused(fn):
        try:
            fn()
        except ValueError as ex:
            return str(ex)
        return None
    home = Path(tempfile.mkdtemp(prefix="orchard-lines-"))
    seed_was, path_was = globals()["SEED"], globals()["PATH"]

    # ---- the seed: today's four, with the numbers the old table stated ----
    old = {"return": ("ret:%d", "return", 21, 1), "dollarvol": ("dvol:%d", "average dollar volume", 21, 1), "smadist": ("close~%~sma:%d", "distance to SMA", 50, 1),
           "netflow": ("sum:%d(flow)", "net flow", 21, 1)}
    S = _seed()
    chk("THE SEED: the four the program ships first, in the old table's order, then CMF over its machine and the ledger's parts (2026-11-04), each flagged shipped", list(S)[:4] == list(old) and S["cmf"]["spec"] == "cmf:{n}" and {"vwapdist", "mom121", "volregime"} <= set(S) and all(S[k]["shipped"] is True for k in S), list(S))
    lang_ = language(home / "none" / "lines.json")
    chk("THE PAGE'S TABLE HOLDS WHAT IT CAN FILL: one open number, one repeated by name; a line with its numbers fixed is on /lines alone until the page's menus read it",
        lang_["vwapdist"]["spec"] == "$vwapdist:%d" and I.resolve(lang_["vwapdist"]["spec"].replace("%d", "21")) == "close~%~(sum:21(dollars)~/~sum:21(volume))" and "mom121" not in lang_ and "volregime" not in lang_ and "mom121" in served(home / "none" / "lines.json")
        and I.resolve("$mom121") == "ret:231(lag:21)" and I.resolve("$volregime") == "std:21(ret:1)~/~std:252(ret:1)" and I.reach("$mom121") == 253 and I.reach("$volregime") == 253 and I.reach("$vwapdist:21") == 21, lang_)
    p0 = home / "none" / "lines.json"
    srv = served(p0)
    chk("THE PAGE'S TABLE IS UNCHANGED: spec (%d the number), words, usual and least as the old table's, what it measures as /machines said; no store yet reads the seed",
        all((srv[k]["spec"], srv[k]["words"], srv[k]["usual"], srv[k]["least"]) == old[k] for k in old) and list(srv)[:4] == list(old) and (srv["cmf"]["spec"], srv["cmf"]["usual"], srv["cmf"]["least"], srv["cmf"]["signed"]) == ("cmf:%d", 20, 1, True)
        and srv["netflow"]["signed"] is True and srv["smadist"]["signed"] is True and srv["return"]["signed"] is True and srv["dollarvol"]["signed"] is False
        and all(srv[k]["measures"] == (RL.measures(old[k][0].replace("%d", "2")) or [None])[0] for k in old) and not p0.exists(), srv)
    chk("the four expand to today's specs, through the one resolver",
        [I.resolve(usual(k, S)) for k in old] == ["ret:21", "dvol:21", "close~%~sma:50", "sum:21(flow)"] and I.resolve("$netflow:63") == "sum:63(flow)", [I.resolve(usual(k, S)) for k in old])

    # ---- every primitive reads through the resolver: a name reads as what it expands to ----
    TAG = "~s/1D"

    def alike(fn, a, b):
        """The name and its expansion: one answer, or one refusal."""
        try:
            want = fn(b)
        except ValueError as ex:
            return refused(lambda: fn(a)) == str(ex)
        return fn(a) == want
    pairs = [("$netflow:21", "sum:21(flow)"), ("$smadist:50", "close~%~sma:50"), ("$return:5~d", "ret:5~d"), ("sma:20($netflow:5)", "sma:20(sum:5(flow))"),
             ("rank~usp500($dollarvol:50)", "rank~usp500(dvol:50)"), ("$smadist:50" + TAG, "close" + TAG + "~%~sma:50" + TAG), ("$netflow:21" + TAG, "sum:21(flow)" + TAG), ("$dollarvol:21", "dvol:21")]
    chk("the name and what it expands to read alike through every primitive: its name, separator, ratio, source, change, source line, costs, machine, value line, signedness; the rules' words, what it measures and how a group takes it",
        all(I.resolve(a) == b and all(alike(fn, a, b) for fn in (I.spec_name, I.ratio_sep, I.split_ratio, I.split_source, I.split_deriv, I.split_of, I.split_costs, F.value_spec, F.signed, RL.family, RL.measures)) for a, b in pairs)
        and I.parse_spec("$netflow:21") == I.parse_spec("sum:21(flow)") and RL.group_take("$netflow:21") == "sum" and RL.group_take("$smadist:50") == "line"
        and RK.split("rank~usp500($dollarvol:50)") == ("sp500", "dvol:50") and RK.is_spec("rank~usp500($dollarvol:50)"), [(a, I.resolve(a)) for a, _b in pairs])
    m_, kind_, fan_ = I.machine("$smadist:2")
    m2, kind2, _f2 = I.machine("close~%~sma:2")
    bars = [{"c": c_} for c_ in (10.0, 12.0, 14.0)]
    chk("the machine of a name steps as the machine of its expansion", [I._feed(m_, kind_, b_) for b_ in bars] == [I._feed(m2, kind2, b_) for b_ in bars] and fan_ is None and I.line_values("$smadist:2", [10.0, 12.0, 14.0]) == I.line_values("close~%~sma:2", [10.0, 12.0, 14.0]))
    chk("A TAG AFTER A NAME GOES ON EACH SIDE WHEN IT EXPANDS TO A RATIO (d4cddfc: the tag after the literal ratio is refused, the two sides read two sizes): both sides read that size; under a machine over it too; after it with a change kept the whole line's",
        I.split_source("$smadist:50" + TAG) == ("close~%~sma:50", None, "1D") and refused(lambda: I.split_source("close~%~sma:50" + TAG)) is not None
        and I.resolve("sma:20($smadist:50)" + TAG) == "sma:20(close~%~sma:50)" + TAG and I.split_source("sma:20($smadist:50)" + TAG) == ("sma:20(close~%~sma:50)", None, "1D")
        and I.resolve("$smadist:50~d" + TAG) == "close" + TAG + "~%~sma:50" + TAG + "~d" and I.resolve("$smadist:50" + TAG + "~d") == "close" + TAG + "~%~sma:50" + TAG + "~d"
        and I.resolve("rank~l($smadist:50" + TAG + ")" + TAG) == "rank~l(close" + TAG + "~%~sma:50" + TAG + ")" + TAG, I.resolve("sma:20($smadist:50)" + TAG))
    chk("a side of a ratio named by each, each tagged; a tag inside a rank's parentheses stays there, the fact's own (never the ratio inside it)",
        I.resolve("$netflow:5" + TAG + "~/~$dollarvol:5" + TAG) == "sum:5(flow)" + TAG + "~/~dvol:5" + TAG and I.resolve("rank~usp500($smadist:50)" + TAG) == "rank~usp500(close~%~sma:50)" + TAG)
    chk("a spec with no name, and a malformed name: the first as it stands, the second refused by the words of the language",
        I.resolve("sum:21(flow)") == "sum:21(flow)" and I.resolve(None) is None and refused(lambda: I.resolve("$Bad")) is not None and refused(lambda: I.spec_name("$nosuch")) is not None)

    chk("A SAVED LINE AS ONE SIDE OF A RATIO: a saved line that is a ratio keeps its own two lines in parentheses, tagged on all its sides; alone it needs none; a line over it reads it whole",
        I.resolve("$smadist:50~/~close") == "(close~%~sma:50)~/~close" and I.resolve("close~/~$smadist:50") == "close~/~(close~%~sma:50)" and I.resolve("$smadist:50") == "close~%~sma:50"
        and I.resolve("sma:5($smadist:50)") == "sma:5(close~%~sma:50)" and I.resolve("$smadist:50" + TAG + "~/~close" + TAG) == "(close" + TAG + "~%~sma:50" + TAG + ")~/~close" + TAG
        and I.resolve("$smadist:50~d~/~close") == "(close~%~sma:50)~d~/~close" and I.split_ratio("$smadist:50~/~close") == ([], "(close~%~sma:50)", "close") and I.ratio_sep("$smadist:50~/~close") == I.RATIO_SEP,
        I.resolve("$smadist:50~/~close"))
    m3, k3, _f3 = I.machine("$smadist:2~/~sma:2")
    m3a, k3a, _x3a = I.machine("close~%~sma:2")
    m3b, k3b, _x3b = I.machine("sma:2")
    bars3 = [{"c": c_} for c_ in (10.0, 12.0, 14.0, 13.0)]
    want3 = [I.two_lines(I._feed(m3a, k3a, b_), I._feed(m3b, k3b, b_)) for b_ in bars3]
    chk("... and its machine steps as those two lines divided: a ratio of a distance and an average", [I._feed(m3, k3, b_) for b_ in bars3] == want3 and want3[-1] is not None, want3)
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
        return {"n": 1, "cols": {s_: [1.0] for s_ in specs}, "marks": {}, "vlines": {}, "rects": {}, "ghosts": {}, "meta": {}, "shades": {}, "rays": {}, "ribbon": {}, "events": {}, "members": []}
    I._lines_at = fake
    try:
        got = I.indicators(["$netflow:21", "sum:21(flow)", "$return:5", "$nosuch:3"], ticker="X")
    finally:
        I._lines_at = lines_at_was
    chk("THE CHART'S DOOR: a name is computed as what it expands to, once beside the same line written out; each is answered under the words that asked, its expansion left out unless asked; a name unknown says so on its own chip, the others drawn",
        calls == [["sum:21(flow)", "ret:5"]] and set(got["cols"]) == {"$netflow:21", "sum:21(flow)", "$return:5"} and "no saved line" in got["meta"]["$nosuch:3"]["error"], (calls, got))
    out_ = I._as_asked({"cols": {"macd:1,2,3:hist": [1], "macd:1,2,3~d": [2]}, "marks": {"macd:1,2,3": []}, "vlines": {}, "rects": {}, "ghosts": {}, "meta": {"macd:1,2,3": {"a": 1}}, "shades": {}, "rays": {}, "ribbon": {}, "events": {}}, {"$m": "macd:1,2,3"}, {})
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
    plain_tag = GR.tag(dict(bk, line="dvol:50"))
    named_tag = "~g" + __import__("selection").packed(bk)
    other = GR.tag({"g": "cluster", "set": "sp500", "window": 3, "res": "1D"})
    top = lambda src: {"buy": [{"exec": "next_open", "while": [{"src": src, "what": "top", "obj": {"num": 5}}]}], "sell": [{"exec": "next_open", "while": [{"src": src, "what": "nottop", "obj": {"num": 5}}]}]}
    chk("A BASKET'S LINE NAMES A SAVED LINE: checked it reads the expansion, so one table for the name and the line written out; a spec carrying its tag resolves to the written tag, by the one resolver and in a rule's rows; another grouping's tag stands as it was",
        GR.check(bk)["line"] == "dvol:50" and GR.tag(bk) == plain_tag and I.resolve("rank" + named_tag + "(close)") == "rank" + plain_tag + "(close)"
        and I.resolve("rank" + other + "(close)") == "rank" + other + "(close)"
        and I.resolve(RL.encode(top("rank" + named_tag + "(close)" + TAG))) == RL.encode(top("rank" + plain_tag + "(close)" + TAG)) and RL.decode(RL.encode(top("rank" + named_tag + "(close)" + TAG))) == RL.decode(RL.encode(top("rank" + plain_tag + "(close)" + TAG)))
        and I.resolve(RL.encode(top("rank" + other + "(close)" + TAG))) == RL.encode(top("rank" + other + "(close)" + TAG)), (I.resolve("rank" + named_tag + "(close)"), plain_tag))

    # ---- who names what: one reader over every store that can carry a name ----
    import books as BK
    import mix as MX
    import paths as PT
    import saved_strategies as SS
    who_home = home / "who"
    (who_home / "books").mkdir(parents=True)
    pl_ = who_home / "lines.json"
    Hh = lambda spec, words: {"spec": spec, "words": words, "holes": [{"hole": "n", "words": "candles", "usual": 5}]}
    pl_.write_text(json.dumps({"lines": {"flowy": dict(Hh("sum:{n}(flow)", "flowy")), "over": dict(Hh("$flowy:{n}~/~close", "over")), "free": dict(Hh("ret:{n}", "free")), "bk": dict(Hh("ret:{n}", "bk")), "tagged": dict(Hh("ret:{n}", "tagged"))}, "removed": []}), encoding="utf-8")
    row_ = lambda s: {"exec": "next_open", "while": [{"src": s, "what": "above", "obj": {"num": 0}}]}
    named_rule = {"buy": [row_("$flowy:21~s/1D")], "sell": [row_("$flowy:21~s/1D")]}
    packed_rule = RL.encode({"buy": [row_("$tagged:3")], "sell": [row_("$tagged:3")]})
    (who_home / "strategies.json").write_text(json.dumps({"leader": {"rule": named_rule, "spec": RL.encode(named_rule)}, "packed": {"rule": {"buy": [], "sell": []}, "spec": packed_rule}, "plain": {"rule": {"buy": [], "sell": []}, "spec": "rule:x"}}), encoding="utf-8")
    (who_home / "mixes.json").write_text(json.dumps({"the mix": {"sleeves": [{"name": "leader", "allocation": 1.0}], "reset": "never", "borrowing": 0}}), encoding="utf-8")
    (who_home / "books" / "b1.json").write_text(json.dumps({"name": "b1", "rule": "mix:the mix", "capital": 1, "mode": "paper"}), encoding="utf-8")
    (who_home / "books" / "b2.json").write_text(json.dumps({"name": "b2", "rule": RL.encode({"buy": [row_("$bk:3")], "sell": [row_("$bk:3")]})}), encoding="utf-8")
    keep = globals()["PATH"], SS.PATH, PT.MIXES, PT.BOOKS
    globals()["PATH"], SS.PATH, PT.MIXES, PT.BOOKS = pl_, who_home / "strategies.json", who_home / "mixes.json", who_home / "books"
    try:
        said_l = refused(lambda: delete("flowy"))
        chk("WHO NAMES WHAT: a saved line named by a saved line and a saved strategy is not deleted; the refusal names each, by its own name", said_l is not None and "the saved line 'over'" in said_l and "the saved strategy 'leader'" in said_l and holds("flowy"), said_l)
        chk("... a name packed in a rule's spec is found; a book's rule too", "the saved strategy 'packed'" in (refused(lambda: delete("tagged")) or "") and "the book 'b2'" in (refused(lambda: delete("bk")) or ""))
        said_s = refused(lambda: SS.delete("leader"))
        chk("ONE RULE FOR EVERY DEFINITION: a saved strategy a mix's sleeve names is refused, by the mix's name; one no mix names goes", said_s is not None and "the mix 'the mix'" in said_s and "plain" not in str(SS.delete("plain")) and "leader" in SS.every(), said_s)
        said_m = refused(lambda: MX.delete("the mix"))
        said_r = refused(lambda: MX.rename("the mix", "another", MX.every()["the mix"]))
        chk("... a saved mix a book trades is refused at its delete and at its rename, by the book's name", said_m is not None and "the book 'b1'" in said_m and said_r is not None and "the book 'b1'" in said_r and "the mix" in MX.every(), (said_m, said_r))
        delete("free")
        chk("a definition nothing names is deleted", not holds("free"))
        said_u = refused(lambda: SS.save("ghost", {"rule": {"buy": [row_("$nosuch:3")], "sell": []}}))
        chk("A SAVED STRATEGY MAY NOT NAME A LINE THAT DOES NOT EXIST: refused at its save, by the line's name", said_u is not None and "nosuch" in said_u and "ghost" not in SS.every(), said_u)
    finally:
        globals()["PATH"], SS.PATH, PT.MIXES, PT.BOOKS = keep

    # ---- the merge ----
    seedf, p = home / "seed.json", home / "store" / "lines.json"
    A = {"spec": "sum:{n}(flow)", "words": "a", "holes": [{"hole": "n", "words": "candles", "usual": 21}], "shipped": True}
    B = {"spec": "ret:{n}", "words": "b", "holes": [{"hole": "n", "words": "candles", "usual": 5}], "shipped": True}
    seedf.write_text(json.dumps({"a": A}), encoding="utf-8")
    merge(p, seedf)
    chk("THE MERGE: an absent store is created from the seed", every(p) == {"a": A} and removed(p) == [], every(p))
    edited = {"spec": "sum:{n}(dollars)", "words": "a", "holes": [{"hole": "n", "words": "candles", "usual": 3}]}
    save("a", edited, p, seedf)
    chk("a save under a shipped key is an edit of that definition: still shipped and now the person's, whatever the body said", every(p)["a"] == dict(edited, shipped=True, edited=True), every(p))
    seedf.write_text(json.dumps({"a": A, "b": B}), encoding="utf-8")
    merge(p, seedf)
    chk("the next start: a new seed key is added, an edit of a shipped key stands", every(p) == {"a": dict(edited, shipped=True, edited=True), "b": B}, every(p))
    B2 = dict(B, spec="ret:{n}~d")
    seedf.write_text(json.dumps({"a": dict(A, spec="sum:{n}(volume)"), "b": B2}), encoding="utf-8")
    merge(p, seedf)
    chk("A SHIPPED LINE NOT EDITED FOLLOWS THE PROGRAM: its new definition reaches this store at the next start; an edited line passes it by", every(p) == {"a": dict(edited, shipped=True, edited=True), "b": B2}, every(p))
    seedf.write_text(json.dumps({"a": A, "b": B}), encoding="utf-8")
    merge(p, seedf)
    delete("b", p, seedf)
    merge(p, seedf)
    chk("a shipped key that was deleted is remembered and not added again", list(every(p)) == ["a"] and removed(p) == ["b"], (every(p), removed(p)))
    NEW = {"spec": "ret:{n}", "words": "my return", "holes": [{"hole": "n", "words": "candles", "usual": 9}]}
    said = refused(lambda: save("b", NEW, p, seedf))
    chk("a new line may not take a shipped key's name, deleted or not", said is not None and "ships" in said, said)
    before = (home / "store" / "lines.json").stat().st_mtime_ns
    merge(p, seedf)
    chk("a start with nothing to add writes nothing", (home / "store" / "lines.json").stat().st_mtime_ns == before)

    # ---- the store's rules, through the resolver on a hand store ----
    globals()["PATH"], globals()["SEED"] = home / "hand.json", seedf
    try:
        H = lambda spec, words, *hs: {"spec": spec, "words": words, "holes": [{"hole": h, "words": "candles", "usual": u} for h, u in hs]}
        save("flowy", H("sum:{n}(flow)", "flowy", ("n", 21)))
        save("dollary", H("sum:{n}(dollars)", "dollary", ("n", 21)))
        save("cmfish", H("$flowy:{n}~/~$dollary:{n}", "cmfish", ("n", 21)))
        save("smad", H("close~%~sma:{n}", "smad", ("n", 50)))
        save("over", H("sma:{m}($cmfish:{n})", "over", ("m", 5), ("n", 21)))
        save("fixed", H("sum:21(flow)", "fixed"))
        chk("NESTING: a saved line names another, the store keeps the name, the resolver expands all the way: a ratio of two, a machine over that, one hole in two places",
            I.resolve("$cmfish:10") == "sum:10(flow)~/~sum:10(dollars)" and I.resolve("$over:3,10") == "sma:3(sum:10(flow)~/~sum:10(dollars))" and table()["cmfish"]["spec"] == "$flowy:{n}~/~$dollary:{n}",
            (I.resolve("$cmfish:10"), I.resolve("$over:3,10")))
        chk("a fixed line: no number, and a number refused by its words", I.resolve("$fixed") == "sum:21(flow)" and "no number" in (refused(lambda: I.resolve("$fixed:5")) or ""))
        chk("the wrong count of numbers refused by the line's words; a name unknown refused by name",
            "2 numbers" in (refused(lambda: I.resolve("$over:5")) or "") and "1 number" in (refused(lambda: I.resolve("$smad:5,6")) or "") and "no saved line named 'nosuch'" == refused(lambda: I.resolve("$nosuch:5")))
        chk("the least is the machine's: through a saved line it fills, the largest over its places", least("poly:{n}", "n") == 5 and least("$flowy:{n}", "n") == 1 and least("sum:{n}(flow)~/~poly:{n}", "n") == 5 and least("rank~usp500(sma:{n}(dollars))", "n") == 1)
        chk("a number below the machine's least refused by the machine, named or written", "at least" in (refused(lambda: I.machine("$flowy:0")) or "") and "at least" in (refused(lambda: I.machine("sum:0(flow)")) or ""))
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
            "one word" in (refused(lambda: save("twin", H("ret:{n}", "SMAD", ("n", 3)))) or "") and "code of its own" in (refused(lambda: save("beta", H("ret:{n}", "bb", ("n", 3)))) or "")
            and refused(lambda: save("Bad Key", H("ret:{n}", "bb", ("n", 3)))) is not None and refused(lambda: save("claim", dict(H("ret:{n}", "bb", ("n", 3)), shipped=True))) is not None)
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
