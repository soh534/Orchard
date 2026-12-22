"""YOUR SAVED STRATEGIES - saved_strategies_5.json in the data repository (paths.STRATEGIES, paths.DATA_HOME); one reader and one writer. A
saved strategy is a recipe that rebuilds itself on any chart: its buy and sell lines, each row naming its line by what it computes (a spec:
an indicator's, or the candle's part on its security and candles - close~s/1D - and where it is read: at one moment - its offset or at entry - or the highest / lowest of its last n or since entry), each line's execution and a sell line's share, the unclear minute, costs, where it lives (on), and the indicators its
rows read as the page defines them (each beside its spec - the one identity: adding the recipe reuses a chip on the chart that computes the
same line). A name is one strategy: saving under a name replaces it. The file is written whole (fileio) and reaches GitHub when it is
committed by the machine as it changes (app/backup.py). Every server on the machine's data reads and writes the same file (THE USER'S ONE SAVED WORK); a test server (the suite's, the gate's) works on a throwaway copy (proving.prepare).

WHO MADE A SAVED STRATEGY: the list is held in two files of one format - the user's (paths.STRATEGIES) and the machine's beside it (paths.machine_made,
created by the machine's first save). Who made an entry is which file holds it, and which file a save writes is whose ask it was - the server's
own reading of the ask (serve.py: X-Orchard-Machine), handed in as `machine`; a recipe carries no maker. A name is one strategy across both: a
machine's save under the user's name is refused, and the user's under the machine's; the machine deletes only its own, the user either; a machine's replace of its
own entry that a book or a mix names is refused (changing what a book trades is never a machine's act). The user's file is never opened for writing
on a machine's ask.

  every(path=None)                        {name: recipe}, both files in name order: what every reader reads, as the store holds it
  listing(path=None)                      {"strategies": every(), "machine": [name]}: what the server serves - who made each entry, from which file holds it
  save(name, recipe, path, machine=)      -> all (the recipe's texts as the writer writes them, whatever the page sent)
  delete(name, path, machine=)            -> all
  unwritten(path=None)                    [(name, where, the text, the writer's)] - every saved text not in the writer's form

Run: python saved_strategies.py"""
import json
import sys
from pathlib import Path

import fileio
import lines
import paths
import env  # noqa: E402,F401                        # where this process stands: where its starter named it, else a session's own (env.stand_as)

PATH = paths.STRATEGIES


def _path(path):
    return Path(path) if path is not None else PATH


NAME_MOST = 80                                  # A SAVED STRATEGY'S NAME: at most this many characters - said at the editor's name box (served beside the store's listing)


def _name(name):
    n = (name or "").strip()
    if not n or len(n) > NAME_MOST:
        raise ValueError("a saved strategy is named: 1 to %d characters (got %r)" % (NAME_MOST, name))
    return n


def _held(p):
    got = fileio.read_json(p) if p.exists() else {}
    if not isinstance(got, dict):
        raise ValueError("%s is not a list of named strategies" % p)
    return got


def _halves(path):
    """(the user's file, the machine's file) and what each holds: a name in both is no list (a name is one strategy) - said, never one chosen."""
    user_p = _path(path)
    machine_p = paths.machine_made(user_p)
    by_user, by_machine = _held(user_p), _held(machine_p)
    both = sorted(set(by_user) & set(by_machine), key=str.casefold)
    if both:
        raise ValueError("%s and %s both hold %s: a name is one strategy" % (user_p.name, machine_p.name, ", ".join(repr(x) for x in both)))
    return user_p, by_user, machine_p, by_machine


def _ordered(got):
    return {k: got[k] for k in sorted(got, key=str.casefold)}


def every(path=None):
    _up, by_user, _mp, by_machine = _halves(path)
    return _ordered(dict(by_user, **by_machine))


def listing(path=None):
    """WHAT THE SERVER SERVES (/saved, and the reply to a save or a delete), from one reading of both files: {"strategies": every(), "machine": [the names
    the machine's file holds, in name order]} - every reader of {"strategies": {name: recipe}} reads the recipes as the store holds them."""
    _up, by_user, _mp, by_machine = _halves(path)
    return {"strategies": _ordered(dict(by_user, **by_machine)), "machine": list(_ordered(by_machine))}


def written(recipe):
    """A RECIPE AS THE WRITER WRITES IT (THE WRITER WRITES EVERY FACT ONE WAY): its rule's spec (rules.written: every line written one way, its saved
    lines kept as their names, its JSON one string), each indicator's spec beside it, and every line its editor's rows read (indicators.written) -
    whatever wrote them. A recipe read and saved is these texts, never the ones that came in."""
    import indicators as I
    import rules as RL

    def rows(x):
        if isinstance(x, list):
            return [rows(v) for v in x]
        if isinstance(x, dict):
            return {k: (I.written(v) if (k in ("src", "chipSpec") and isinstance(v, str)) else rows(v)) for k, v in x.items()}
        return x
    out = dict(recipe)
    if isinstance(out.get("spec"), str) and out["spec"]:
        out["spec"] = RL.written(out["spec"]) if out["spec"].startswith("rule:") else I.written(out["spec"])
    if isinstance(out.get("indicators"), list):
        out["indicators"] = [dict(d, spec=I.written(d["spec"])) if isinstance(d, dict) and isinstance(d.get("spec"), str) else d for d in out["indicators"]]
    if "rule" in out:
        out["rule"] = rows(out["rule"])
    return out


def unwritten(path=None):
    """EVERY SAVED TEXT NOT IN THE WRITER'S FORM: [(name, where, the text, the writer's)] - none once the store holds one spelling of each fact."""
    out = []
    for name, rec in every(path).items():
        w = written(rec)
        if w.get("spec") != rec.get("spec"):
            out.append((name, "spec", rec.get("spec"), w.get("spec")))
        for k, (a, b) in enumerate(zip(rec.get("indicators") or [], w.get("indicators") or [])):
            if a != b:
                out.append((name, "indicators[%d]" % k, a.get("spec"), b.get("spec")))
        if w.get("rule") != rec.get("rule"):
            out.append((name, "rule", None, None))
    return out


def save(name, recipe, path=None, *, machine):
    """Saved into the file of whose ask it is (`machine`: the server's reading of the ask) - the user's file is never written on the machine's ask."""
    n = _name(name)
    recipe = written(recipe) if isinstance(recipe, dict) else recipe
    rule = recipe.get("rule") if isinstance(recipe, dict) else None
    if not isinstance(rule, dict) or not isinstance(rule.get("buy"), list) or not isinstance(rule.get("sell"), list):
        raise ValueError("a saved strategy is a recipe with buy and sell lines: %r" % (recipe,))
    if not isinstance(recipe.get("spec"), str) or not recipe["spec"]:
        raise ValueError("%s: a saved strategy carries its spec - the rule as the page asks it, what every run, book and chart of it reads" % n)
    with fileio.folder_lock(_path(path)):                     # ONE WRITER AT A TIME (2026-11-10): every server on the machine's data saves to the one list; both files are in its folder
        gone = lines.unknown_names(recipe)
        if gone:
            raise ValueError("%s names a saved line that does not exist: %s" % (n, ", ".join(gone)))   # the construction holds no name that resolves to nothing
        user_p, by_user, machine_p, by_machine = _halves(path)
        if machine and n in by_user:
            raise ValueError("%r is the user's saved strategy: the machine saves under a name of its own" % n)
        if not machine and n in by_machine:
            raise ValueError("%r is the machine's saved strategy: save yours under another name, and that one is yours" % n)
        if machine and n in by_machine:
            lines.refuse_if_named("strategy", n, "the machine's saved strategy %r" % n, how="changing what they trade is the user's act, never the machine's")
        p, got = (machine_p, by_machine) if machine else (user_p, by_user)
        got[n] = recipe
        fileio.write_json(p, _ordered(got), indent=1)
    return every(path)


def delete(name, path=None, *, machine):
    """The machine deletes only its own; the user deletes either (it is the user's list). A strategy something kept names is not deleted, whoever asks."""
    n = _name(name)
    with fileio.folder_lock(_path(path)):
        user_p, by_user, machine_p, by_machine = _halves(path)
        if n not in by_user and n not in by_machine:
            raise ValueError("no saved strategy named %r" % n)
        if machine and n in by_user:
            raise ValueError("%r is the user's saved strategy: the machine deletes only its own" % n)
        lines.refuse_if_named("strategy", n, "the saved strategy %r" % n)
        p, got = (machine_p, by_machine) if n in by_machine else (user_p, by_user)
        del got[n]
        fileio.write_json(p, got, indent=1)
    return every(path)


def _selftest():
    import scratch
    fails = []

    def chk(name, cond, note=""):
        print(("PASS  " if cond else "FAIL  ") + name + ("" if cond else "  " + str(note)))
        if not cond:
            fails.append(name)
    p = Path(scratch.folder(prefix="orchard-saved-")) / "strategies.json"
    import rules as _RL
    R = {"rule": {"buy": [{"when": None, "while": [{"src": "rsi:2~s/1D", "what": "below", "obj": {"num": 5}}]}], "sell": []}, "exec": {"entry": "next_open"},
         "indicators": [{"spec": "rsi:2~s/1D", "def": {"key": "rsi", "period": 2, "sres": "1D"}}],
         "spec": _RL.written("rule:" + __import__("base64").urlsafe_b64encode(b'{"buy": [{"while": [{"src": "rsi:2~s/1D", "what": "below", "obj": {"num": 5}}], "exec": "next_open"}], "sell": [{"while": [{"src": "rsi:2~s/1D", "what": "above", "obj": {"num": 70}}], "exec": "next_open"}]}').decode("ascii").rstrip("="))}
    chk("nothing saved: none", every(p) == {})
    save("rsi2", R, p, machine=False); save("Alpha", dict(R, exec={"entry": "resting"}), p, machine=False); save("beta", R, p, machine=False)
    chk("saved in name order, case aside: Alpha, beta, rsi2 - each recipe as given", list(every(p)) == ["Alpha", "beta", "rsi2"] and every(p)["rsi2"] == R and every(p)["Alpha"]["exec"] == {"entry": "resting"})
    save("rsi2", dict(R, exec={"entry": "resting"}), p, machine=False)
    chk("a name is one strategy: saving under it again replaces it", list(every(p)) == ["Alpha", "beta", "rsi2"] and every(p)["rsi2"]["exec"] == {"entry": "resting"})
    delete("beta", p, machine=False)
    chk("deleted: gone from the file", list(every(p)) == ["Alpha", "rsi2"])
    bad = []
    bare = {k: v for k, v in R.items() if k != "spec"}
    for fn in (lambda: save("", R, p, machine=False), lambda: save("x" * 81, R, p, machine=False), lambda: save("x", {"rule": {"buy": []}}, p, machine=False), lambda: save("x", bare, p, machine=False), lambda: save("x", dict(R, spec=""), p, machine=False), lambda: delete("nope", p, machine=False)):
        try:
            fn()
        except ValueError as e:
            bad.append(str(e))
    chk("loud: no name, a name too long, a recipe without its sell lines, a recipe without its spec or with an empty one, deleting a name never saved - and nothing of them is saved",
        len(bad) == 6 and "carries its spec" in bad[3] and "carries its spec" in bad[4] and "x" not in every(p), bad)
    import json as _json
    import base64 as _b64
    as_page = lambda r: "rule:" + _b64.urlsafe_b64encode(_json.dumps(r).encode("utf-8")).decode("ascii").rstrip("=")   # the page's own key order
    rr = {"sell": [{"while": [{"src": "rsi:2.0~s/1D", "what": "above", "obj": {"num": 70.0}}], "exec": "next_open"}], "buy": [{"while": [{"src": "(rsi:2)~s/1D", "what": "below", "obj": {"num": 5}}], "exec": "next_open"}]}
    R2 = dict(R, spec=as_page(rr), indicators=[{"spec": "rsi:2.0~s/1D", "def": {"key": "rsi"}}], rule={"buy": [{"when": None, "while": [{"src": "rsi:2.0~s/1D", "chipSpec": "(rsi:2)~s/1D", "what": "below", "obj": {"num": 5}}]}], "sell": []})
    q = Path(scratch.folder(prefix="orchard-saved-")) / "strategies.json"
    import fileio as _fio
    _fio.write_json(q, {"page": R2}, indent=1)                      # a store written before the writer: the page's texts as they came
    before = unwritten(q)
    save("page", R2, q, machine=False)
    got = every(q)["page"]
    chk("THE WRITER WRITES EVERY FACT ONE WAY - a saved strategy's: a store holding the page's spelling is listed, every text of it (%d); saved, the recipe holds the writer's texts - its spec one string decoding to the same rule, its indicator and its rows' lines written one way - and nothing is listed" % len(before),
        len(before) == 3 and got["spec"] == _RL.written(as_page(rr)) and _RL.decode(got["spec"]) == _RL.decode(as_page(rr)) and got["indicators"][0]["spec"] == "rsi:2~s/1D"
        and got["rule"]["buy"][0]["while"][0]["src"] == "rsi:2~s/1D" and got["rule"]["buy"][0]["while"][0]["chipSpec"] == "rsi:2~s/1D" and unwritten(q) == [], (before, got.get("spec")))

    def as_kept(line, key):
        """A recipe reading one line (a hand-built formula, or a saved line picked by its name) as the page saves it: its rule's spec, its row, its indicator."""
        rr_ = {"buy": [{"while": [{"src": line, "what": "above", "obj": {"num": 0}}], "exec": "next_open"}], "sell": [{"while": [{"src": line, "what": "below", "obj": {"num": 0}}], "exec": "next_open"}]}
        return {"spec": as_page(rr_), "indicators": [{"spec": line, "def": key}],
                "rule": {"buy": [{"when": None, "while": [{"src": line, "chipSpec": line, "what": "above", "obj": {"num": 0}}], "exec": "next_open"}], "sell": []}}
    k = Path(scratch.folder(prefix="orchard-saved-")) / "strategies.json"
    formula, name = "sma:20(dollars)~s/1D", "$dollarvol:20~s/1D"
    save("built by hand", as_kept(formula, {"key": "sma", "period": 20, "of": "dollars", "sres": "1D"}), k, machine=False)
    save("picked by name", as_kept(name, {"key": "dollarvol", "period": 20, "sres": "1D"}), k, machine=False)
    kept = every(k)
    texts = lambda r: (_json.loads(_RL.text_of(r["spec"]))["buy"][0]["while"][0]["src"], r["indicators"][0]["spec"], r["rule"]["buy"][0]["while"][0]["src"], r["rule"]["buy"][0]["while"][0]["chipSpec"])
    chk("A SAVED STRATEGY IS SERVED AS THE STORE HOLDS IT - ONE WRITER SPELLS EVERY SAVED TEXT: with the line table holding the average dollar volume as an SMA over the dollar volume, a recipe saved with that "
        "formula built by hand comes back as the formula in its spec, its indicator, its row's line and its chip's; one saved with the saved line picked by its name comes back as the name; what the store returns is its file",
        lines.table()["dollarvol"]["spec"] == "sma:{n}(dollars)" and texts(kept["built by hand"]) == (formula,) * 4 and texts(kept["picked by name"]) == (name,) * 4
        and kept == fileio.read_json(k), {n_: texts(r) for n_, r in kept.items()})
    _who_made_rig(chk, R)
    print("RESULT:", "ALL PASS" if not fails else "%d FAIL" % len(fails))
    return not fails


def _who_made_rig(chk, R):
    """WHO MADE A SAVED STRATEGY: the user's file and the machine's beside it, on a throwaway folder whose mixes and books are its own."""
    import json as _json
    import scratch
    global PATH
    w = Path(scratch.folder(prefix="orchard-who-"))
    user_file, machine_file = w / "strategies.json", paths.machine_made(w / "strategies.json")
    (w / "books").mkdir()
    was = PATH, paths.MIXES, paths.BOOKS
    PATH, paths.MIXES, paths.BOOKS = user_file, w / "mixes.json", w / "books"      # who names what (lines.kept_names) reads this folder's list, mixes and books

    bytes_of = lambda p: p.read_bytes() if p.exists() else None
    held = lambda p: fileio.read_json(p) if p.exists() else {}

    def refused(fn):
        try:
            fn()
        except ValueError as e:
            return str(e)
        return None
    try:
        save("a user's", R, user_file, machine=False)
        user_bytes = bytes_of(user_file)
        all_ = save("its", dict(R, exec={"entry": "resting"}), user_file, machine=True)
        chk("WHO MADE A SAVED STRATEGY: a machine's save of a new name lands in the machine's file beside the user's, the user's file's bytes unchanged; the list is both, in name order, and the machine's names are said",
            machine_file.exists() and list(held(machine_file)) == ["its"] and bytes_of(user_file) == user_bytes and list(all_) == ["a user's", "its"] and all_ == every(user_file)
            and listing(user_file)["machine"] == ["its"] and all_["its"]["exec"] == {"entry": "resting"}, (all_.keys(), listing(user_file)["machine"]))
        machine_bytes = bytes_of(machine_file)
        s_ = refused(lambda: save("a user's", dict(R, exec={"entry": "x"}), user_file, machine=True))
        d_ = refused(lambda: delete("a user's", user_file, machine=True))
        chk("...a machine's save or delete of a name the user holds is refused, in words, and neither file's bytes move",
            s_ is not None and "the user's saved strategy" in s_ and d_ is not None and "deletes only its own" in d_ and bytes_of(user_file) == user_bytes and bytes_of(machine_file) == machine_bytes, (s_, d_))
        m_ = refused(lambda: save("its", R, user_file, machine=False))
        chk("...the user's save under a name the machine holds is refused with words that say it is the machine's and that another name makes it the user's; neither file moves",
            m_ is not None and "the machine's saved strategy" in m_ and "another name" in m_ and bytes_of(user_file) == user_bytes and bytes_of(machine_file) == machine_bytes, m_)
        save("its", R, user_file, machine=True)
        save("its book", R, user_file, machine=True)
        save("its mix", R, user_file, machine=True)
        save("a user's book", R, user_file, machine=False)
        (w / "books" / "b.json").write_text(_json.dumps({"name": "b", "rule": "saved:its book"}), encoding="utf-8")
        (w / "books" / "h.json").write_text(_json.dumps({"name": "h", "rule": "saved:a user's book"}), encoding="utf-8")
        fileio.write_json(w / "mixes.json", {"the mix": {"sleeves": [{"name": "its mix", "allocation": 1.0}], "reset": "never", "borrowing": 0}})
        machine_bytes = bytes_of(machine_file)
        b_ = refused(lambda: save("its book", dict(R, exec={"entry": "x"}), user_file, machine=True))
        x_ = refused(lambda: save("its mix", dict(R, exec={"entry": "x"}), user_file, machine=True))
        chk("...a machine's replace of its own entry that a book or a mix names is refused, each holder by its name, and its file does not move; one nothing names it replaces",
            b_ is not None and "the book 'b'" in b_ and "the user's act" in b_ and x_ is not None and "the mix 'the mix'" in x_ and bytes_of(machine_file) == machine_bytes
            and every(user_file)["its"]["exec"] == R["exec"], (b_, x_))
        save("a user's book", dict(R, exec={"entry": "resting"}), user_file, machine=False)
        chk("...the user's own replace of their own entry a book names behaves as before: replaced", every(user_file)["a user's book"]["exec"] == {"entry": "resting"} and "a user's book" not in listing(user_file)["machine"])
        user_bytes = bytes_of(user_file)
        after = delete("its", user_file, machine=False)
        n_ = refused(lambda: delete("its book", user_file, machine=False))
        chk("...the user deletes the machine's entry - gone from its file, the user's file's bytes unchanged; what a book names stays, whoever asks",
            "its" not in after and "its" not in held(machine_file) and bytes_of(user_file) == user_bytes and n_ is not None and "the book 'b'" in n_, n_)
        fileio.write_json(machine_file, dict(held(machine_file), **{"a user's": R}))
        chk("...a name both files hold is no list: said, never one of them chosen", (refused(lambda: every(user_file)) or "").find("a name is one strategy") > 0)
    finally:
        PATH, paths.MIXES, paths.BOOKS = was


if __name__ == "__main__":
    sys.exit(0 if _selftest() else 1)
