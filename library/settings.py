"""THE MACHINE'S SETTINGS (2026-12-17): what the machine's owner gives the code and no file of the code holds - the price vendor's key
(POLYGON_API_KEY) and the contact the filings service is told who asks (SEC_CONTACT). Each is read one way, here and nowhere else: the
process's own environment first (a child holds what its starter handed down: the gate's suite runs in a worktree with no .env), else the
checkout's .env (NAME=value lines); neither = Missing, an error naming the setting and both places. A value is never printed.

  NAMES                    every setting
  get(name)                the value this process uses, or Missing
  in_file(env_file, name)  its value in an .env file, or None when the file or the line is not there
  held(env_file)           {name: value} of every NAME=value line the file gives, a setting of this version or not - what the supervisor hands
                           down to the children it starts
  without(environ)         the environment with no setting in it - what a proving instance, a candidate's pass and a rig's bare child get

Run: python settings.py (the rig)."""
import os
import sys
from pathlib import Path

import env  # noqa: E402,F401                        # where this process stands: where its starter named it, else a session's own (env.stand_as)

ROOT = Path(__file__).resolve().parent.parent
NAMES = ("POLYGON_API_KEY", "SEC_CONTACT")


class Missing(RuntimeError):
    """A setting neither in the environment nor in the checkout's .env: the work that needs it cannot be done, and says so."""


def _lines(env_file):
    """THE FILE'S LINES, ONE READING FOR in_file AND held: {name: value or None} of every NAME=value line, the first of a name standing (a comment,
    a blank line or a line with no name before its = is no line; an empty value is None)."""
    f = Path(env_file)
    out = {}
    if not f.exists():
        return out
    for line in f.read_text(encoding="utf-8").splitlines():
        name, eq, value = line.partition("=")
        if eq and name and not name.startswith("#") and name == name.strip():
            out.setdefault(name, value.strip() or None)
    return out


def in_file(env_file, name):
    return _lines(env_file).get(name)


def get(name, root=None):
    if name not in NAMES:
        raise ValueError("not a setting: %r (the settings are %s)" % (name, ", ".join(NAMES)))
    if (os.environ.get(name) or "").strip():
        return os.environ[name].strip()
    f = Path(ROOT if root is None else root) / ".env"
    v = in_file(f, name)
    if v is None:
        raise Missing("the setting %s is not given: put %s=... in %s, or in this process's environment" % (name, name, f))
    return v


def held(env_file):
    """EVERY LINE THE FILE GIVES, NOT ONLY THE NAMES THIS VERSION KNOWS: the starter may be older than what it starts (a landing's release is
    started by the supervisor of the version before it), so a filter by this version's NAMES would keep from a newer release the very setting
    it was made to read. What is handed down is the file whole; the one who reads a setting judges it (get)."""
    return {n: v for n, v in _lines(env_file).items() if v is not None}


def without(environ):
    return {k: v for k, v in environ.items() if k not in NAMES}


def _selftest():
    import scratch
    fails = []

    def check(what, ok, got=""):
        print(("PASS  " if ok else "FAIL  ") + what, "" if ok else got)
        if not ok:
            fails.append(what)
    saved = {n: os.environ.pop(n, None) for n in NAMES}
    try:
        root = Path(scratch.folder(prefix="settings-rig-"))
        try:
            get("SEC_CONTACT", root)
            check("a setting in neither place is Missing", False, "no error")
        except Missing as e:
            check("a setting in neither place is Missing, naming the setting and both places", "SEC_CONTACT" in str(e) and str(root / ".env") in str(e) and "environment" in str(e), str(e))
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
        (root / "lines.env").write_text("# A=comment\n\nNEWER=0.0.0.0\n=no name\nno line\nEMPTY=\nNEWER=second\n", encoding="utf-8")
        check("held: a comment, a blank line, a line with no name and an empty value are no lines; a name's first line stands, as in_file reads it",
              held(root / "lines.env") == {"NEWER": "0.0.0.0"} and in_file(root / "lines.env", "NEWER") == "0.0.0.0" and in_file(root / "lines.env", "EMPTY") is None, held(root / "lines.env"))
        check("held: no file = nothing", held(root / "none.env") == {})
        check("without: no setting is left, everything else is", without({"POLYGON_API_KEY": "a", "SEC_CONTACT": "b", "PATH": "p"}) == {"PATH": "p"})
        try:
            get("PATH", root)
            check("only a setting is read here", False, "no error")
        except ValueError:
            check("only a setting is read here: another name is refused", True)
    finally:
        for n, v in saved.items():
            os.environ.pop(n, None)
            if v is not None:
                os.environ[n] = v
    print("RESULT:", "ALL PASS" if not fails else "FAILURES: %s" % fails)
    return not fails


if __name__ == "__main__":
    sys.exit(0 if _selftest() else 1)
