# -*- coding: utf-8 -*-
"""THE ONE-TIME MOVE OF A MACHINE'S BROKER VALUES INTO ITS SETTINGS (2026-12-18). Before, what a person gave the IBKR connection lived in
three files of the broker's folder (.local/ibkr): paper_login.json (the paper username and password), paper.json (the gateway's connection:
{"gateway": true, "port": 5000}, its presence telling the supervisor to start the gateway) and config.json (the live account's OAuth
consumer key, tokens and realm). Now they are settings (library/settings.py, library/brokers): one line of .env each. This command reads the
three old files under the broker folder named and writes the corresponding lines into the .env named, run once on a machine BEFORE the code that reads
the settings lands; it is deleted in the change after that landing.

  python app/move_broker_settings.py --move <the broker folder> <the .env file> [--replace]
  python app/move_broker_settings.py --selftest     the rig, on invented files with invented values in a scratch folder

What it writes: IBKR_PAPER_USERNAME and IBKR_PAPER_PASSWORD from paper_login.json's username and password; IBKR_LIVE_CONSUMER_KEY,
IBKR_LIVE_ACCESS_TOKEN and IBKR_LIVE_ACCESS_TOKEN_SECRET from config.json's consumer_key, access_token and access_token_secret, and
IBKR_LIVE_REALM from its realm when that is not the setting's default. A file's values are moved whole or not at all, as its reader read
them: a login or keys not wholly filled in were no connection before, and are none after. paper.json holds no value of a person's: it is
read only to refuse when it names a port or host other than the code's (brokers.GATEWAY_PORT, this computer), which the settings could not
carry. The .env: a setting's line already there with the same value is left as it is; with another value the move refuses, naming it,
unless --replace; a setting not there is appended. Every other line stays byte for byte as it was, and the file is written whole, through a
temporary file and a rename (fileio.write_bytes), never half. The old files are not changed or removed.

IT SAYS NAMES AND COUNTS, NEVER A VALUE - not in what it prints, not in a refusal."""
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT / "library"))
import env  # noqa: E402,F401                        # where this process stands: where its starter named it, else a session's own (env.stand_as)
import fileio  # noqa: E402
import modes  # noqa: E402
import settings  # noqa: E402
import brokers  # noqa: E402

MODES = {
    "--move": {"<broker_folder>": str, "<env_file>": str, "--replace": None},
    "--selftest": {},
}
FROM_FILES = {                                         # the old file -> {its key: the setting it becomes}, in the order the lines are written
    "paper_login.json": {"username": "IBKR_PAPER_USERNAME", "password": "IBKR_PAPER_PASSWORD"},
    "config.json": {"consumer_key": "IBKR_LIVE_CONSUMER_KEY", "access_token": "IBKR_LIVE_ACCESS_TOKEN", "access_token_secret": "IBKR_LIVE_ACCESS_TOKEN_SECRET", "realm": "IBKR_LIVE_REALM"},
}
WHOLE = {"paper_login.json": brokers.PAPER_LOGIN, "config.json": brokers.LIVE_KEYS}   # what a file's reader needed filled in for it to be a connection


class Refused(RuntimeError):
    """The move does not write: its words name files, keys and settings, never a value."""


def _read(folder, name):
    p = Path(folder) / name
    if not p.exists():
        return None
    try:
        got = json.loads(p.read_text(encoding="utf-8-sig"))
    except (ValueError, UnicodeDecodeError) as ex:
        raise Refused("%s cannot be read as JSON (%s)" % (p, type(ex).__name__))
    if not isinstance(got, dict):
        raise Refused("%s does not hold a JSON object" % p)
    return got


def wanted(folder):
    """-> ({setting: value} to be in the .env, [what is said of the old files, in names]) from the old files under `folder`."""
    out, said = {}, []
    pj = _read(folder, "paper.json")
    if pj is not None:
        if pj.get("port") not in (None, brokers.GATEWAY_PORT, str(brokers.GATEWAY_PORT)):
            raise Refused("paper.json names a port other than %d, the gateway's port in the code now: the settings cannot carry it" % brokers.GATEWAY_PORT)
        if pj.get("host") not in (None, "127.0.0.1", "localhost"):
            raise Refused("paper.json names a host other than this computer: the settings cannot carry it")
        other = sorted(set(pj) - {"gateway", "port", "host"})
        said.append("paper.json: no value of a person's, nothing to move" + ("; its keys %s were read by no code" % ", ".join(other) if other else ""))
    for fname, keys in FROM_FILES.items():
        got = _read(folder, fname)
        if got is None:
            said.append("%s: not there" % fname)
            continue
        vals = {keys[k]: got[k] for k in keys if isinstance(got.get(k), str) and got[k] != ""}
        bad = sorted(keys[k] for k in keys if k in got and got[k] not in (None, "") and not isinstance(got[k], str))
        if bad:
            raise Refused("%s holds a value that is not text for %s" % (fname, ", ".join(bad)))
        other = sorted(set(got) - set(keys))
        if not all(n in vals for n in WHOLE[fname]):
            said.append("%s: not wholly filled in (%s), so no connection before and none moved" % (fname, ", ".join(n for n in WHOLE[fname] if n not in vals) + " empty"))
            continue
        if vals.get("IBKR_LIVE_REALM") == settings.TABLE["IBKR_LIVE_REALM"].default:
            del vals["IBKR_LIVE_REALM"]
            said.append("%s: its realm is the setting's default, so IBKR_LIVE_REALM is not written" % fname)
        for n, v in vals.items():
            if v != v.strip() or "\n" in v or "\r" in v:
                raise Refused("%s's value for %s begins or ends with a space or holds a line break, which a settings line cannot hold" % (fname, n))
        if other:
            said.append("%s: its keys %s were read by no code, and are not moved" % (fname, ", ".join(other)))
        out.update(vals)
    return out, said


def _line_name(raw):
    """The setting a line of the .env gives (as settings reads it), or None for a comment, a blank line or no NAME=value line."""
    text = raw.decode("utf-8-sig").strip()
    if not text or text.startswith("#"):
        return None
    name, eq, _ = text.partition("=")
    return name.strip() if eq else None


def move(folder, env_file, replace=False):
    """Write the old files' values into `env_file` -> the words said (names and counts). Refused, writing nothing, on a setting the .env
    gives another value (unless `replace`), on a .env settings cannot read, or on an old file the settings cannot carry."""
    env_file = Path(env_file)
    want, said = wanted(folder)
    try:
        have = settings.held(env_file)                     # the .env as every reader reads it: a line it cannot read is refused here too
    except settings.Bad as ex:
        raise Refused(str(ex))
    differ = [n for n, v in want.items() if n in have and have[n] != v]
    if differ and not replace:
        raise Refused("the .env %s already gives %s another value: nothing written (--replace writes over them)" % (env_file, ", ".join(differ)))
    raw = env_file.read_bytes() if env_file.exists() else b""
    lines = raw.splitlines(keepends=True)
    nl = b"\r\n" if b"\r\n" in raw else b"\n"
    wrote, replaced, same, done = [], [], [], set()
    out = []
    for ln in lines:
        n = _line_name(ln)
        if n in want and n not in done:
            done.add(n)
            if have.get(n) == want[n]:
                same.append(n)
                out.append(ln)
            else:
                ending = ln[len(ln.rstrip(b"\r\n")):] or nl
                lead = b"\xef\xbb\xbf" if ln.startswith(b"\xef\xbb\xbf") else b""
                out.append(lead + ("%s=%s" % (n, want[n])).encode("utf-8") + ending)
                replaced.append(n)
            continue
        out.append(ln)
    kept = len(lines) - len(done)
    tail = [n for n in want if n not in done]
    if tail and out and not out[-1].endswith((b"\n", b"\r")):
        out[-1] = out[-1] + nl
    for n in tail:
        out.append(("%s=%s" % (n, want[n])).encode("utf-8") + nl)
        wrote.append(n)
    if wrote or replaced:
        fileio.write_bytes(env_file, b"".join(out))
    words = ["wrote %d setting%s%s" % (len(wrote), "" if len(wrote) == 1 else "s", (": " + ", ".join(wrote)) if wrote else ""),
             "replaced %d%s" % (len(replaced), (": " + ", ".join(replaced)) if replaced else ""),
             "already there with the same value %d%s" % (len(same), (": " + ", ".join(same)) if same else ""),
             "%d other line%s kept as %s" % (kept, "" if kept == 1 else "s", "they were" if kept != 1 else "it was")]
    return ["; ".join(words)] + said


def _selftest():
    import os
    import scratch
    ok = True

    def chk(nm, cond, note=""):
        nonlocal ok
        ok = ok and bool(cond)
        print(("PASS " if cond else "FAIL "), nm, "" if cond else note)
    home = Path(scratch.folder(prefix="orchard-move-rig-"))
    V = {"u": "rig-user-qx71", "p": "rig-pass-qx72", "ck": "RIGCONSUMERQX73", "at": "rig-token-qx74", "ats": "rig-secret-qx75=="}   # invented, each findable in any output
    seen = []

    def run(folder, env_file, replace=False):
        try:
            said = move(folder, env_file, replace)
        except Refused as ex:
            said = ["REFUSED " + str(ex)]
        seen.extend(said)
        return said

    def plant(folder, files):
        folder.mkdir(parents=True, exist_ok=True)
        for name, body in files.items():
            (folder / name).write_text(body if isinstance(body, str) else json.dumps(body), encoding="utf-8")
        return {name: (folder / name).read_bytes() for name in files}
    full = {"paper_login.json": {"username": V["u"], "password": V["p"]}, "paper.json": {"gateway": True, "port": 5000},
            "config.json": {"consumer_key": V["ck"], "access_token": V["at"], "access_token_secret": V["ats"], "realm": "limited_poa"}}
    a = home / "a" / "ibkr"
    olds = plant(a, full)
    env_a = home / "a" / ".env"
    before = b"# Orchard's settings\r\nPOLYGON_API_KEY=a-vendor-key\r\n\r\nSEC_CONTACT=Jane Doe jane@example.com\r\nOTHER = x  \r\n"
    env_a.write_bytes(before)
    said = run(a, env_a)
    after = env_a.read_bytes()
    chk("the move writes the five given settings after every other line, each other line byte for byte as it was, in the file's own line ending",
        after.startswith(before) and after[len(before):] == ("IBKR_PAPER_USERNAME=%s\r\nIBKR_PAPER_PASSWORD=%s\r\nIBKR_LIVE_CONSUMER_KEY=%s\r\nIBKR_LIVE_ACCESS_TOKEN=%s\r\nIBKR_LIVE_ACCESS_TOKEN_SECRET=%s\r\n"
                                                             % (V["u"], V["p"], V["ck"], V["at"], V["ats"])).encode("utf-8"), said)
    read_back = {n: settings.in_file(env_a, n) for n in settings.NAMES}
    chk("...and settings read them back as the old files held them, the realm its default", read_back["IBKR_PAPER_USERNAME"] == V["u"] and read_back["IBKR_PAPER_PASSWORD"] == V["p"]
        and read_back["IBKR_LIVE_CONSUMER_KEY"] == V["ck"] and read_back["IBKR_LIVE_ACCESS_TOKEN"] == V["at"] and read_back["IBKR_LIVE_ACCESS_TOKEN_SECRET"] == V["ats"]
        and read_back["IBKR_LIVE_REALM"] is None and read_back["POLYGON_API_KEY"] == "a-vendor-key")
    chk("...it says names and counts: five written, the five other lines kept", said[0] == "wrote 5 settings: IBKR_PAPER_USERNAME, IBKR_PAPER_PASSWORD, IBKR_LIVE_CONSUMER_KEY, "
        "IBKR_LIVE_ACCESS_TOKEN, IBKR_LIVE_ACCESS_TOKEN_SECRET; replaced 0; already there with the same value 0; 5 other lines kept as they were", said)
    chk("...and the old files are as they were", all((a / n).read_bytes() == b for n, b in olds.items()))
    said2 = run(a, env_a)
    chk("a second move changes nothing and says so", env_a.read_bytes() == after and said2[0].startswith("wrote 0 settings; replaced 0; already there with the same value 5"), said2)
    env_b = home / "b.env"
    env_b.write_bytes(b"IBKR_PAPER_PASSWORD=another\nPOLYGON_API_KEY=k")
    said3 = run(a, env_b)
    chk("a setting the .env gives another value: refused, naming it, nothing written", said3[0].startswith("REFUSED") and "IBKR_PAPER_PASSWORD" in said3[0]
        and env_b.read_bytes() == b"IBKR_PAPER_PASSWORD=another\nPOLYGON_API_KEY=k", said3)
    said4 = run(a, env_b, replace=True)
    got_b = env_b.read_bytes()
    chk("...told to replace, the line is written over where it stands, a last line without its ending given one, the rest appended",
        got_b.startswith(("IBKR_PAPER_PASSWORD=%s\nPOLYGON_API_KEY=k\nIBKR_PAPER_USERNAME=%s\n" % (V["p"], V["u"])).encode()) and said4[0].startswith("wrote 4 settings")
        and "replaced 1: IBKR_PAPER_PASSWORD" in said4[0], (said4,))
    c = home / "c" / "ibkr"
    plant(c, {"paper_login.json": {"username": V["u"], "password": ""}, "config.json": {"consumer_key": V["ck"], "access_token": V["at"], "access_token_secret": V["ats"], "realm": "test_realm", "note": "x"}})
    env_c = home / "c" / ".env"
    said5 = run(c, env_c)
    chk("a login not wholly filled in moves nothing of it; a realm other than the default is written; a key no code read is named, not moved; no .env before = one made",
        settings.in_file(env_c, "IBKR_PAPER_USERNAME") is None and settings.in_file(env_c, "IBKR_LIVE_REALM") == "test_realm"
        and any("paper_login.json: not wholly filled in (IBKR_PAPER_PASSWORD empty)" in x for x in said5) and any("its keys note were read by no code" in x for x in said5), said5)
    d = home / "d" / "ibkr"
    plant(d, {"paper.json": {"gateway": True, "port": 5001}})
    said6 = run(d, home / "d.env")
    chk("a paper.json naming another port is refused: the settings cannot carry it", said6[0].startswith("REFUSED") and "port other than 5000" in said6[0] and not (home / "d.env").exists(), said6)
    e = home / "e" / "ibkr"
    plant(e, {"paper_login.json": {"username": V["u"], "password": V["p"] + " "}})
    said7 = run(e, home / "e.env")
    chk("a value a settings line cannot hold (a space at its end) is refused, naming the setting", said7[0].startswith("REFUSED") and "IBKR_PAPER_PASSWORD" in said7[0], said7)
    f = home / "f" / "ibkr"
    plant(f, {"paper_login.json": "{\"username\": \"%s\", " % V["u"]})
    said8 = run(f, home / "f.env")
    chk("an old file that is not JSON is refused, naming the file", said8[0].startswith("REFUSED") and "cannot be read as JSON" in said8[0], said8)
    env_g = home / "g.env"
    env_g.write_bytes(b"POLYGON_API_KEY=k\nnot a line\n")
    said9 = run(a, env_g)
    chk("a .env settings cannot read is refused, nothing written", said9[0].startswith("REFUSED") and env_g.read_bytes() == b"POLYGON_API_KEY=k\nnot a line\n", said9)
    import subprocess
    env_h = home / "h.env"
    r = subprocess.run([sys.executable, str(Path(__file__).resolve()), "--move", str(a), str(env_h)], capture_output=True, text=True, timeout=120, encoding="utf-8", errors="replace")
    r2 = subprocess.run([sys.executable, str(Path(__file__).resolve()), "--move", str(d), str(env_h)], capture_output=True, text=True, timeout=120, encoding="utf-8", errors="replace")
    seen.extend([r.stdout, r.stderr, r2.stdout, r2.stderr])
    chk("the command, run as a person runs it, prints the names and counts and exits 0; refused, it prints REFUSED and its reason and exits 1",
        r.returncode == 0 and r.stdout.startswith("wrote 5 settings: IBKR_PAPER_USERNAME") and r2.returncode == 1 and r2.stdout.startswith("REFUSED: paper.json names a port"), (r.returncode, r.stdout, r2.returncode, r2.stdout))
    leaked = [x for x in seen if any(v in x for v in V.values())]
    chk("NO VALUE IN ANY WORD IT SAID, written or refused (%d lines)" % len(seen), not leaked and len(seen) >= 9, leaked)
    left = [p for p in home.rglob("*.tmp")] + [p for p in home.rglob("*~*")]
    chk("no temporary file left beside a .env", not left, left)
    print("RESULT:", "ALL PASS" if ok else "FAILURES")
    return ok


if __name__ == "__main__":
    mode, opt = modes.asked(sys.argv[1:], MODES, "app/move_broker_settings.py")
    if mode == "--selftest":
        sys.exit(0 if _selftest() else 1)
    try:
        for line in move(opt["broker_folder"], opt["env_file"], bool(opt.get("--replace"))):
            print(line)
    except Refused as ex:
        print("REFUSED:", ex)
        sys.exit(1)
