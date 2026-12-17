"""PROVISION (2026-09-09; 2026-12-17, a first launch makes its own machine): the Python this runs in holds what the code needs, at the
versions proven here - requirements.txt (what the code itself uses) installed with constraints.txt (the pins of everything those need) - or
the start stops, with the package tool's own last words. Run by the supervisor at every start and at every landing, in the venv the
starter made (app/launch.bat); once everything is there, pip is not run and nothing is asked of the network.

  1. THE PYTHON   its version is the one .python-version names (the one the pins were proven on), or nothing is installed
  2. THE PACKAGES what lacks is derived (every pin of constraints.txt held at its version, which covers all requirements.txt asks: the rig
                  holds that); nothing lacking, pip is not run at all. Else pip installs both lists; a failure ends here: exit 1, pip's words
                  above it. The first time it says how much and how long
  3. OPTIONAL     each said as optional by what it is for, its failure said and the start going on: the CUDA build of torch where an NVIDIA
                  card is (the net trains on the CPU without it); the browser Playwright drives (the IBKR gateway's sign-in, a landing's
                  warm, the suite; the app's pages need none)

Exit 0: ready; 1: stopped, said. Run: python app/provision.py --install (the supervisor's word); its rig: python app/provision.py --selftest.
Any other word, or none, is refused named, and nothing is installed (MODES, read by library/modes.py)."""
import importlib.metadata
import re
import shutil
import subprocess
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "library"))
import env  # noqa: E402,F401                        # where this process stands: where its starter named it, else a session's own (env.stand_as)
import modes  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
CUDA_INDEX = "https://download.pytorch.org/whl/cu126"
_PIN = re.compile(r"^([A-Za-z0-9][A-Za-z0-9._\[\]-]*)==(\S+)")
MODES = {"--install": {}, "--selftest": {}}


def say(line):
    print("provision: " + line, flush=True)


def wanted_python(root=ROOT):
    """The Python version the code runs on, 'major.minor': .python-version's first line - the one place it is named (launch.bat reads it too)."""
    return (Path(root) / ".python-version").read_text(encoding="ascii").strip()


def pins(root=ROOT):
    """{name as pip normalizes it: version} of every pin constraints.txt holds."""
    out = {}
    for line in (Path(root) / "constraints.txt").read_text(encoding="utf-8").splitlines():
        m = _PIN.match(line.strip())
        if m:
            out[_norm(m.group(1))] = m.group(2)
    return out


def _norm(name):
    return re.sub(r"[-_.]+", "-", name).lower()


def missing(want):
    """The pins of {name: version} this Python does not hold at that version."""
    out = []
    for name, version in sorted(want.items()):
        try:
            if importlib.metadata.version(name).split("+")[0] != version:   # a build's own label (torch's +cpu, +cu126) is the same version
                out.append(name)
        except importlib.metadata.PackageNotFoundError:
            out.append(name)
    return out


def pip_install(*words):
    """pip's install, its words on this process's output as they come. -> its exit code."""
    return subprocess.run([sys.executable, "-m", "pip", "install", "--disable-pip-version-check", "-q", *words]).returncode


def main(root=ROOT):
    root = Path(root)
    want, have = wanted_python(root), "%d.%d" % sys.version_info[:2]
    if have != want:
        say("this Python is %s and Orchard runs on Python %s (.python-version): nothing installed. Delete the folder .venv and start again; "
            "the starter makes it with Python %s." % (have, want, want))
        return 1
    pinned = pins(root)
    lacking = missing(pinned)
    if lacking:                                                         # WHAT IS INSTALLED IS WHAT LACKS: nothing lacking, pip is not run, so nothing of pip's can stop a start
        say("installing %d of the %d packages Orchard uses - the first time a few minutes (about 900 MB once installed, half of it torch); "
            "later starts take seconds" % (len(lacking), len(pinned)))
        if pip_install("-r", str(root / "requirements.txt"), "-c", str(root / "constraints.txt")) != 0:
            say("the packages did not install (pip's words are above): the start stops here")
            return 1
        say("the packages are installed")
    _cuda(pinned)
    _browser()
    return 0


def _cuda(pinned):
    """OPTIONAL: an NVIDIA card gets the CUDA build of torch at the pinned version (PyPI's Windows torch is the CPU's)."""
    if not shutil.which("nvidia-smi"):
        return
    try:
        import torch
        if torch.version.cuda is not None:
            return
    except ImportError:
        pass
    say("an NVIDIA card is here: installing the CUDA build of torch %s (optional - the net trains on the CPU without it; about 2.5 GB)" % pinned["torch"])
    if pip_install("--upgrade", "--force-reinstall", "--no-deps", "torch==%s" % pinned["torch"], "--index-url", CUDA_INDEX) != 0:
        say("the CUDA build of torch did not install (pip's words are above): torch stays on the CPU, and the start goes on")


def _browser():
    """OPTIONAL: the browser Playwright drives, at the build this Playwright names (about 150 MB the first time; nothing once it is there)."""
    r = subprocess.run([sys.executable, "-m", "playwright", "install", "chromium"], capture_output=True, text=True, encoding="utf-8", errors="replace")
    if r.returncode != 0:
        last = ((r.stdout or "") + (r.stderr or "")).strip().splitlines()[-5:]
        say("the browser Playwright drives did not install - optional: the IBKR gateway's sign-in, a landing's warm and the suite need it, the "
            "app's pages do not; the start goes on. Its words: %s" % " / ".join(last))


def _asked_closure(root, pinned):
    """The packages requirements.txt asks, with their extras, and all those ask in turn on this machine (markers read against this Python),
    that constraints.txt does not pin -> [name] (read from the packages this Python holds: the rig's question, never the start's)."""
    from packaging.requirements import Requirement
    todo, seen, out = [], set(), []
    for line in (Path(root) / "requirements.txt").read_text(encoding="utf-8").splitlines():
        line = line.split("#", 1)[0].strip()
        if line:
            r = Requirement(line)
            todo.append((_norm(r.name), tuple(sorted(r.extras))))
    while todo:
        name, extras = todo.pop()
        if (name, extras) in seen:
            continue
        seen.add((name, extras))
        if name not in pinned:
            out.append(name)
            continue
        for spec in importlib.metadata.requires(name) or []:
            r = Requirement(spec)
            if r.marker is None or any(r.marker.evaluate({"extra": x}) for x in (extras or ("",))):
                todo.append((_norm(r.name), tuple(sorted(r.extras))))
    return sorted(set(out))


def _selftest():
    import scratch
    fails = []

    def check(what, ok, got=""):
        print(("PASS  " if ok else "FAIL  ") + what, "" if ok else got)
        if not ok:
            fails.append(what)
    req = {}
    for line in (ROOT / "requirements.txt").read_text(encoding="utf-8").splitlines():
        m = _PIN.match(line.strip())
        if m:
            req[_norm(re.sub(r"\[.*", "", m.group(1)))] = m.group(2)
    named = [ln.strip() for ln in (ROOT / "requirements.txt").read_text(encoding="utf-8").splitlines() if ln.strip() and not ln.strip().startswith("#")]
    pinned = pins()
    check("every line of requirements.txt is one package at one version", len(req) == len(named) and len(req) > 0, (req, named))
    check("every package requirements.txt names is pinned in constraints.txt at the same version", all(pinned.get(n) == v for n, v in req.items()),
          {n: (v, pinned.get(n)) for n, v in req.items() if pinned.get(n) != v})
    check("this Python is the version .python-version names, the one the pins are proven on", wanted_python() == "%d.%d" % sys.version_info[:2], (wanted_python(), sys.version))
    root = Path(scratch.folder(prefix="provision-rig-"))
    (root / ".python-version").write_text("2.7\n", encoding="ascii")
    calls = []
    was = globals()["pip_install"]
    globals()["pip_install"] = lambda *words: calls.append(words) or 0
    try:
        code = main(root)
        check("a Python of another version than .python-version names installs nothing and stops (exit 1)", code == 1 and calls == [], (code, calls))
        (root / ".python-version").write_text("%d.%d\n" % sys.version_info[:2], encoding="ascii")
        (root / "requirements.txt").write_text("zqzq-none==1.0\n", encoding="utf-8")
        (root / "constraints.txt").write_text("zqzq-none==1.0\n", encoding="utf-8")
        globals()["pip_install"] = lambda *words: calls.append(words) or 1
        code = main(root)
        check("an install that fails stops the start (exit 1) before anything optional", code == 1 and len(calls) == 1 and "-c" in calls[0], (code, calls))
        held_pin = "packaging==%s\n" % importlib.metadata.version("packaging")
        (root / "requirements.txt").write_text(held_pin, encoding="utf-8")
        (root / "constraints.txt").write_text(held_pin, encoding="utf-8")
        calls.clear()
        optional = []
        was_opt = globals()["_cuda"], globals()["_browser"]
        globals()["_cuda"], globals()["_browser"] = (lambda pinned: optional.append("cuda")), (lambda: optional.append("browser"))
        try:
            code = main(root)
        finally:
            globals()["_cuda"], globals()["_browser"] = was_opt
        check("NOTHING LACKING, NOTHING RUN: every pin held at its version, pip is not called - a pip that would fail cannot stop the start (exit 0), "
              "and the optional parts are still looked at", code == 0 and calls == [] and optional == ["cuda", "browser"], (code, calls, optional))
    finally:
        globals()["pip_install"] = was
    asked = _asked_closure(ROOT, pinned)
    check("WHAT IS PINNED COVERS WHAT IS ASKED: every package requirements.txt asks, with its extras, and everything those ask on this machine "
          "(their markers read), is pinned in constraints.txt - so 'every pin held' means nothing requirements.txt asks lacks", asked == [], asked)
    print("RESULT:", "ALL PASS" if not fails else "FAILURES: %s" % fails)
    return not fails


if __name__ == "__main__":
    mode, _ = modes.asked(sys.argv[1:], MODES, "app/provision.py")
    if mode == "--selftest":
        sys.exit(0 if _selftest() else 1)
    sys.exit(main())
