"""YOUR SAVED STRATEGIES (2026-10-15) - saved_strategies_5.json in a person's own repository (paths.STRATEGIES, paths.DATA_HOME); one reader and one writer. A
saved strategy is a recipe that rebuilds itself on any chart: its buy and sell lines, each row naming its line by what it computes (a spec:
an indicator's, or the candle's part on its security and candles - close~s/1D - and where it is read: at one moment - its offset or at entry - or the highest / lowest of its last n or since entry), each line's execution and a sell line's share, the unclear minute, costs, where it lives (on), and the indicators its
rows read as the page defines them (each beside its spec - the one identity: adding the recipe reuses a chip on the chart that computes the
same line). A name is one strategy: saving under a name replaces it. The file is written whole (fileio) and reaches GitHub when it is
committed by the machine as it changes (app/backup.py). The live server reads and writes it there; a dev server and a test server (the suite's, the gate's) each work on a copy of their own (2026-11-05).

  every(path=None)               {name: recipe}, in name order: what the server serves (the list, and the reply to a save or a delete), as the store holds it
  save(name, recipe, path=None)  -> all (the recipe's texts as the writer writes them, whatever the page sent)
  delete(name, path=None)        -> all
  unwritten(path=None)           [(name, where, the text, the writer's)] - every saved text not in the writer's form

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


def _name(name):
    n = (name or "").strip()
    if not n or len(n) > 80:
        raise ValueError("a saved strategy is named: 1 to 80 characters (got %r)" % name)
    return n


def every(path=None):
    p = _path(path)
    got = fileio.read_json(p) if p.exists() else {}
    if not isinstance(got, dict):
        raise ValueError("%s is not a list of named strategies" % p)
    return {k: got[k] for k in sorted(got, key=str.casefold)}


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


def save(name, recipe, path=None):
    n = _name(name)
    recipe = written(recipe) if isinstance(recipe, dict) else recipe
    rule = recipe.get("rule") if isinstance(recipe, dict) else None
    if not isinstance(rule, dict) or not isinstance(rule.get("buy"), list) or not isinstance(rule.get("sell"), list):
        raise ValueError("a saved strategy is a recipe with buy and sell lines: %r" % (recipe,))
    if not isinstance(recipe.get("spec"), str) or not recipe["spec"]:
        raise ValueError("%s: a saved strategy carries its spec - the rule as the page asks it, what every run, book and chart of it reads" % n)
    with fileio.folder_lock(_path(path)):                     # ONE WRITER AT A TIME (2026-11-10): live and the dev server save to the one list
        gone = lines.unknown_names(recipe)
        if gone:
            raise ValueError("%s names a saved line that does not exist: %s" % (n, ", ".join(gone)))   # the construction holds no name that resolves to nothing
        got = every(path)
        got[n] = recipe
        fileio.write_json(_path(path), {k: got[k] for k in sorted(got, key=str.casefold)}, indent=1)
    return every(path)


def delete(name, path=None):
    n = _name(name)
    with fileio.folder_lock(_path(path)):
        got = every(path)
        if n not in got:
            raise ValueError("no saved strategy named %r" % n)
        lines.refuse_if_named("strategy", n, "the saved strategy %r" % n)
        del got[n]
        fileio.write_json(_path(path), got, indent=1)
    return every(path)


def _selftest():
    import tempfile
    fails = []

    def chk(name, cond, note=""):
        print(("PASS  " if cond else "FAIL  ") + name + ("" if cond else "  " + str(note)))
        if not cond:
            fails.append(name)
    p = Path(tempfile.mkdtemp(prefix="orchard-saved-")) / "strategies.json"
    import rules as _RL
    R = {"rule": {"buy": [{"when": None, "while": [{"src": "rsi:2~s/1D", "what": "below", "obj": {"num": 5}}]}], "sell": []}, "exec": {"entry": "next_open"},
         "indicators": [{"spec": "rsi:2~s/1D", "def": {"key": "rsi", "period": 2, "sres": "1D"}}],
         "spec": _RL.written("rule:" + __import__("base64").urlsafe_b64encode(b'{"buy": [{"while": [{"src": "rsi:2~s/1D", "what": "below", "obj": {"num": 5}}], "exec": "next_open"}], "sell": [{"while": [{"src": "rsi:2~s/1D", "what": "above", "obj": {"num": 70}}], "exec": "next_open"}]}').decode("ascii").rstrip("="))}
    chk("nothing saved: none", every(p) == {})
    save("rsi2", R, p); save("Alpha", dict(R, exec={"entry": "resting"}), p); save("beta", R, p)
    chk("saved in name order, case aside: Alpha, beta, rsi2 - each recipe as given", list(every(p)) == ["Alpha", "beta", "rsi2"] and every(p)["rsi2"] == R and every(p)["Alpha"]["exec"] == {"entry": "resting"})
    save("rsi2", dict(R, exec={"entry": "resting"}), p)
    chk("a name is one strategy: saving under it again replaces it", list(every(p)) == ["Alpha", "beta", "rsi2"] and every(p)["rsi2"]["exec"] == {"entry": "resting"})
    delete("beta", p)
    chk("deleted: gone from the file", list(every(p)) == ["Alpha", "rsi2"])
    bad = []
    bare = {k: v for k, v in R.items() if k != "spec"}
    for fn in (lambda: save("", R, p), lambda: save("x" * 81, R, p), lambda: save("x", {"rule": {"buy": []}}, p), lambda: save("x", bare, p), lambda: save("x", dict(R, spec=""), p), lambda: delete("nope", p)):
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
    q = Path(tempfile.mkdtemp(prefix="orchard-saved-")) / "strategies.json"
    import fileio as _fio
    _fio.write_json(q, {"page": R2}, indent=1)                      # a store written before the writer: the page's texts as they came
    before = unwritten(q)
    save("page", R2, q)
    got = every(q)["page"]
    chk("THE WRITER WRITES EVERY FACT ONE WAY - a saved strategy's: a store holding the page's spelling is listed, every text of it (%d); saved, the recipe holds the writer's texts - its spec one string decoding to the same rule, its indicator and its rows' lines written one way - and nothing is listed" % len(before),
        len(before) == 3 and got["spec"] == _RL.written(as_page(rr)) and _RL.decode(got["spec"]) == _RL.decode(as_page(rr)) and got["indicators"][0]["spec"] == "rsi:2~s/1D"
        and got["rule"]["buy"][0]["while"][0]["src"] == "rsi:2~s/1D" and got["rule"]["buy"][0]["while"][0]["chipSpec"] == "rsi:2~s/1D" and unwritten(q) == [], (before, got.get("spec")))

    def as_kept(line, key):
        """A recipe reading one line (a hand-built formula, or a saved line picked by its name) as the page saves it: its rule's spec, its row, its indicator."""
        rr_ = {"buy": [{"while": [{"src": line, "what": "above", "obj": {"num": 0}}], "exec": "next_open"}], "sell": [{"while": [{"src": line, "what": "below", "obj": {"num": 0}}], "exec": "next_open"}]}
        return {"spec": as_page(rr_), "indicators": [{"spec": line, "def": key}],
                "rule": {"buy": [{"when": None, "while": [{"src": line, "chipSpec": line, "what": "above", "obj": {"num": 0}}], "exec": "next_open"}], "sell": []}}
    k = Path(tempfile.mkdtemp(prefix="orchard-saved-")) / "strategies.json"
    formula, name = "sma:20(dollars)~s/1D", "$dollarvol:20~s/1D"
    save("built by hand", as_kept(formula, {"key": "sma", "period": 20, "of": "dollars", "sres": "1D"}), k)
    save("picked by name", as_kept(name, {"key": "dollarvol", "period": 20, "sres": "1D"}), k)
    kept = every(k)
    texts = lambda r: (_json.loads(_RL.text_of(r["spec"]))["buy"][0]["while"][0]["src"], r["indicators"][0]["spec"], r["rule"]["buy"][0]["while"][0]["src"], r["rule"]["buy"][0]["while"][0]["chipSpec"])
    chk("A SAVED STRATEGY IS SERVED AS THE STORE HOLDS IT - ONE WRITER SPELLS EVERY SAVED TEXT: with the line table holding the average dollar volume as an SMA over the dollar volume, a recipe saved with that "
        "formula built by hand comes back as the formula in its spec, its indicator, its row's line and its chip's; one saved with the saved line picked by its name comes back as the name; what the store returns is its file",
        lines.table()["dollarvol"]["spec"] == "sma:{n}(dollars)" and texts(kept["built by hand"]) == (formula,) * 4 and texts(kept["picked by name"]) == (name,) * 4
        and kept == fileio.read_json(k), {n_: texts(r) for n_, r in kept.items()})
    print("RESULT:", "ALL PASS" if not fails else "%d FAIL" % len(fails))
    return not fails


if __name__ == "__main__":
    sys.exit(0 if _selftest() else 1)
