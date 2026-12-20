"""THE DOOR'S POINTERS: nothing lands without a Fable model's review of that exact commit, or the owner's word for it. The judge is the door
(Code.door in app/supervisor.py); this only finds a line and hands the machine's running supervisor a pointer at it - the transcript's path
and the byte the line begins at. The supervisor reads that one line as the door reads it, keeps the pointer only when the line opens the
door for the commit it names, and answers the words that open it or why it does not: this prints that answer and exits by it. The records
have that one writer; no state folder is shared by convention, and a session in any checkout or worktree gets the same answer. An accept
names a commit the supervisor can read (in the live repository's store, or on the remote the machine follows, settings UPDATES_FROM): work from another clone is pushed to its queue
branch first, and held there until its review - the held alert is the review's ask.

  python app/review.py accept <sha>   run by the reviewing model in its own session: points at the line of this very call, once the app
                                      has written it (the call's own end bounds the wait)
  python app/review.py word <sha>     run in the session the owner said `land <sha>` in, in that turn, by any model: points at the owner's
                                      line - the whole prompt land <sha> - and says it back: its text, its moment, its platform
  python app/review.py --selftest

The session is the one the app tells this process it runs in (CLAUDE_CODE_SESSION_ID); its transcript is that session's file in the app's
folder for a project. An accept is the reviewing session's own line: a subagent may read for a review, the accept is never delegated - a
subagent's process is told its parent's session and its own lines are written only in the agent's own file, so an accept it runs finds no
line of its own, and the door reads no agent's file.
"""
import json
import os
import re
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "library"))
import paths  # noqa: E402
import settings  # noqa: E402
import transcript_line  # noqa: E402                # THE READING OF A LINE: who said it and the commit it names, the door's own
import env  # noqa: E402,F401                        # where this process stands: where its starter named it, else a session's own (env.stand_as)

SHA = re.compile(r"[0-9a-f]{7,40}")
DOOR = "http://127.0.0.1:%d/review" % paths.SUPERVISOR_PORT     # the machine's running supervisor: the door's one reader and the records' one writer


class Refused(Exception):
    """What was asked opens nothing; the words say why."""


def _git(repo, *a):
    return subprocess.run(["git", "-C", str(repo), *a], capture_output=True, text=True, timeout=120, encoding="utf-8", errors="replace")


def _one_commit(prefix, repo):
    """The one commit a short sha names in this repository (fetched once from the remote the machine follows, settings UPDATES_FROM, when it names
    none), refused when it names more than one; on a machine that follows no remote, refused saying so."""
    for fetched in (False, True):
        r = _git(repo, "rev-parse", "--verify", prefix + "^{commit}")
        if r.returncode == 0:
            return r.stdout.strip()
        if "ambiguous" in r.stderr:
            raise Refused("%s names more than one commit: write more of its sha" % prefix)
        if not fetched:
            remote = settings.get("UPDATES_FROM", root=repo)
            if remote is None:
                raise Refused("%s names no commit in this repository, and this machine follows no remote to fetch it from (settings UPDATES_FROM)" % prefix)
            _git(repo, "fetch", "-q", remote)
    raise Refused("%s names no commit, even after a fetch" % prefix)


def resolve(written, repo=ROOT):
    """THE ONE COMMIT A WRITTEN SHA NAMES (the door's reading of a sha): its full sha. A sha is the commit's own hash, so it names one commit
    and cannot be written before the commit exists; written shorter than seven characters, or naming no commit or more than one, it names
    none."""
    written = (written or "").lower()
    if not SHA.fullmatch(written):
        raise Refused("%r is not a commit's sha of seven characters or more" % written)
    return _one_commit(written, repo)


def commit_time(sha, repo=ROOT):
    """The moment the commit was made (its committer's time, seconds): no line older than it can name it."""
    return int(_git(repo, "log", "-1", "--format=%ct", sha).stdout.strip())


def own_transcript(env=None, home=None):
    """The transcript of the session this process runs in, as the app names the session to its processes."""
    env = os.environ if env is None else env
    sid = env.get("CLAUDE_CODE_SESSION_ID")
    if not sid:
        raise Refused("this is not run in a session of the app (no CLAUDE_CODE_SESSION_ID), so there is no line to point at")
    found = sorted(((home or Path.home()) / ".claude" / "projects").glob("*/%s.jsonl" % sid))
    if len(found) != 1:
        raise Refused("the session %s has %d transcripts in the app's folders (%s), so which holds its line cannot be known" % (sid, len(found), [str(f) for f in found]))
    return found[0]


def hand(pointer, door=DOOR):
    """The pointer handed to the machine's running supervisor; its answer: {"sha", "opened"} or {"why"}. None answering opens nothing."""
    req = urllib.request.Request(door, data=json.dumps(pointer).encode("utf-8"), headers={"Content-Type": "application/json"}, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=120) as r:
            return json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as ex:                       # something answered, and it is not the door: say what answered
        raise Refused("the supervisor at %s answered %d %s, not the door's reading (one that has no /review yet?): the door read nothing, and nothing is kept"
                      % (door, ex.code, (ex.read() or b"").decode("utf-8", "replace").strip()[:80] or ex.reason))
    except (urllib.error.URLError, OSError, ValueError) as ex:
        raise Refused("no supervisor answers at %s (%s): the door read nothing, and nothing is kept" % (door, ex))


def _answer(written, transcript, off, door):
    got = hand({"written": written, "transcript": str(transcript), "offset": off}, door)
    if not got.get("opened"):
        raise Refused("the door does not open for %s: %s (nothing is kept)" % (got.get("sha") or written, got.get("why") or "no answer"))
    print("the door opens for %s: %s" % (got["sha"], got["opened"]))
    return got


def accept(written, transcript, door=DOOR, bound=None, t0=None):
    """Point the door at this call's own line - the line of this turn holding a shell call that runs review.py accept <written> - and say
    what the door answers."""
    written = (written or "").lower()
    if not SHA.fullmatch(written):
        raise Refused("%r is not a commit's sha of seven characters or more" % written)
    print("accept %s: waiting for this call's own line in %s" % (written, transcript), flush=True)
    holds = lambda d: ("accept", written) in transcript_line.named(d)
    try:
        off, d, _ = transcript_line.await_line(transcript, b"review.py", holds, bound, t0 if t0 is not None else time.time(), "the line of this accept")
    except transcript_line.Unknown as ex:
        raise Refused(str(ex))
    return _answer(written, transcript, off, door)


def word(written, transcript, door=DOOR):
    """Point the door at the owner's line of this turn - the whole prompt land <written> - say it back, and say what the door answers."""
    written = (written or "").lower()
    if not SHA.fullmatch(written):
        raise Refused("%r is not a commit's sha of seven characters or more" % written)
    holds = lambda d: ("land", written) in transcript_line.named(d)
    try:
        off, d, _ = transcript_line.await_line(transcript, b"queued_command", holds, 0, time.time(), "the owner's word")
    except transcript_line.Unknown:
        raise Refused("no line of the owner's own in this turn of %s is the prompt land %s: run this in the turn the owner said it" % (transcript, written))
    print("the owner's word: %r, said at %s on %s (the line at byte %d of %s)" % (transcript_line.own_text(d).strip(), d.get("timestamp"), transcript_line.said_by(d)[1], off, transcript))
    return _answer(written, transcript, off, door)


def _selftest():
    import io
    import shutil
    import scratch
    import threading
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    fails = []

    def chk(name, cond, note=""):
        print(("PASS " if cond else "FAIL "), name, "" if cond else note)
        if not cond:
            fails.append(name)

    tmp = Path(scratch.folder(prefix="review-rig-"))
    srv = None
    try:
        repo = tmp / "repo"
        subprocess.run(["git", "init", "-q", str(repo)], check=True)
        g = lambda *a: _git(repo, "-c", "user.email=r@r", "-c", "user.name=r", *a)
        (repo / "f.txt").write_text("x\n", encoding="utf-8")
        g("add", "f.txt")
        g("commit", "-q", "-m", "one")
        sha = g("rev-parse", "HEAD").stdout.strip()
        tree = g("rev-parse", "HEAD^{tree}").stdout.strip()
        import hashlib
        by4, i = {}, 0
        while True:                                            # two commits sharing the first four characters of their sha: an ambiguous prefix, made
            body = ("tree %s\nauthor r <r@r> 0 +0000\ncommitter r <r@r> 0 +0000\n\nc%d\n" % (tree, i)).encode()
            h = hashlib.sha1(b"commit %d\0" % len(body) + body).hexdigest()
            if h[:4] in by4:
                break
            by4[h[:4]], i = body, i + 1
        for b_ in (by4[h[:4]], body):
            subprocess.run(["git", "-C", str(repo), "hash-object", "-t", "commit", "-w", "--stdin"], input=b_, capture_output=True, check=True)
        chk("A WRITTEN SHA NAMES ONE COMMIT: its full sha from seven characters; a prefix naming two commits refused and said so; one naming none, or too short, refused",
            resolve(sha[:7], repo) == sha and "more than one commit" in _refused(lambda: _one_commit(h[:4], repo)) and "seven characters" in _refused(lambda: resolve(sha[:6], repo))
            and "names no commit" in _refused(lambda: resolve("abcdef0123", repo)))
        far, other = tmp / "far.git", tmp / "other"
        subprocess.run(["git", "clone", "-q", "--bare", str(repo), str(far)], check=True)
        subprocess.run(["git", "clone", "-q", str(far), str(other)], check=True)
        (other / "g.txt").write_text("y\n", encoding="utf-8")
        _git(other, "add", "g.txt")
        _git(other, "-c", "user.email=r@r", "-c", "user.name=r", "commit", "-q", "-m", "two")
        _git(other, "push", "-q", "origin", "HEAD:refs/heads/two")
        two = _git(other, "rev-parse", "HEAD").stdout.strip()
        g("remote", "add", "far", str(far))
        follow_was = os.environ.pop("UPDATES_FROM", None)
        try:
            not_followed = _refused(lambda: resolve(two[:9], repo))
            (repo / ".env").write_text("UPDATES_FROM=far\n", encoding="utf-8")
            followed = resolve(two[:9], repo)
        finally:
            (repo / ".env").unlink(missing_ok=True)
            if follow_was is not None:
                os.environ["UPDATES_FROM"] = follow_was
        chk("A COMMIT NOT HERE IS FETCHED FROM THE REMOTE THE MACHINE FOLLOWS: with no UPDATES_FROM the answer says this machine follows no remote, and fetches nothing; with UPDATES_FROM=far it is fetched from far and named",
            "follows no remote" in not_followed and followed == two, (not_followed, followed))
        home = tmp / "home"
        tr = home / ".claude" / "projects" / "a-project" / "s1.jsonl"
        tr.parent.mkdir(parents=True)
        prompt = {"type": "user", "turnPosition": {"promptIndex": 4}, "origin": {"kind": "human"}, "clientPlatform": "desktop_app", "timestamp": "2026-01-01T00:00:00Z",
                  "message": {"role": "user", "content": [{"type": "text", "text": "<system-reminder>land %s</system-reminder>" % sha[:7]}, {"type": "text", "text": "review it"}]}}
        tr.write_text(json.dumps(prompt) + "\n", encoding="utf-8")
        chk("THE SESSION'S TRANSCRIPT is the file of the session the app names to the process, in the app's folders; none named, none found: refused",
            own_transcript({"CLAUDE_CODE_SESSION_ID": "s1"}, home) == tr and "not run in a session" in _refused(lambda: own_transcript({}, home))
            and "0 transcripts" in _refused(lambda: own_transcript({"CLAUDE_CODE_SESSION_ID": "s2"}, home)))
        handed, answers = [], []

        class RiggedDoor(BaseHTTPRequestHandler):           # the door's answers, scripted: what review.py prints and exits by
            def log_message(self, *a):
                pass

            def do_POST(self):
                handed.append(json.loads(self.rfile.read(int(self.headers["Content-Length"])).decode("utf-8")))
                a = answers.pop(0)
                if isinstance(a, int):                         # a supervisor without /review: its own not-found
                    self.send_response(a)
                    self.send_header("Content-Length", "9")
                    self.end_headers()
                    self.wfile.write(b"not found")
                    return
                data = json.dumps(a).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)
        srv = ThreadingHTTPServer(("127.0.0.1", 0), RiggedDoor)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        door = "http://127.0.0.1:%d/review" % srv.server_address[1]

        def call_line(model, cid, command):
            return json.dumps({"type": "assistant", "timestamp": "2026-01-01T00:00:01Z", "message": {"id": "m_" + cid, "model": model,
                               "content": [{"type": "tool_use", "id": cid, "name": "Bash", "input": {"command": command}}]}}) + "\n"

        def later(text, after=0.3):
            def go():
                time.sleep(after)
                with open(tr, "a", encoding="utf-8") as f:
                    f.write(text)
            t = threading.Thread(target=go)
            t.start()
            return t

        def run(fn):
            out, was = io.StringIO(), sys.stdout
            sys.stdout = out
            try:
                said = _refused(fn)
            finally:
                sys.stdout = was
            return out.getvalue(), said

        size_was = tr.stat().st_size
        answers.append({"sha": sha, "opened": "accepted by claude-fable-x at 2026-01-01T00:00:01Z"})
        t = later(call_line("claude-fable-x", "a1", "python app/review.py accept %s" % sha[:9]))
        out, said = run(lambda: accept(sha[:9], tr, door))
        t.join()
        chk("AN ACCEPT HANDS THE DOOR A POINTER AT THIS CALL'S OWN LINE, waited for until the app writes it, and prints the door's own words: the line's first byte, the sha as written",
            not said and handed[-1] == {"written": sha[:9], "transcript": str(tr), "offset": size_was} and "the door opens for %s: accepted by claude-fable-x" % sha in out, (handed, out, said))
        for why in ("its line is not in a transcript of this project's own folder (x)", "its line is older than the commit, so it cannot name it",
                    "the supervisor cannot read the commit it names: abcdef0123 names no commit, even after a fetch"):
            answers.append({"sha": sha, "why": why})
            out, said = run(lambda: accept(sha[:9], tr, door))
            chk("...THE DOOR'S REFUSAL IS ITS ANSWER: %s - printed, exit by it, nothing kept" % why.split(",")[0], why in said and "nothing is kept" in said and "opens for" not in out, (out, said))
        size_owner = tr.stat().st_size
        with open(tr, "a", encoding="utf-8") as f:
            f.write(json.dumps(dict(prompt, turnPosition={"promptIndex": 5}, message={"role": "user", "content": "land %s" % sha[:8]})) + "\n")
        answers.append({"sha": sha, "opened": "on the owner's word, said at 2026-01-01T00:00:00Z on desktop_app"})
        out, said = run(lambda: word(sha[:8], tr, door))
        chk("THE OWNER'S WORD: the owner's own line of this turn, the whole prompt land <sha>, said back and handed in (the reminder's words in an earlier line never read as the owner's)",
            not said and handed[-1] == {"written": sha[:8], "transcript": str(tr), "offset": size_owner} and "the owner's word: 'land %s'" % sha[:8] in out
            and "on the owner's word" in out, (handed[-1], out, said))
        n_handed = len(handed)
        for text in ("do not land %s" % sha[:8], "land %s?" % sha[:8]):
            with open(tr, "a", encoding="utf-8") as f:
                f.write(json.dumps(dict(prompt, turnPosition={"promptIndex": 6}, message={"role": "user", "content": text})) + "\n")
            chk("...a prompt that only holds the words (%r) is no word: refused, nothing handed" % text, "is the prompt land" in run(lambda: word(sha[:8], tr, door))[1] and len(handed) == n_handed)
        answers.append(404)
        with open(tr, "a", encoding="utf-8") as f:
            f.write(call_line("claude-fable-x", "a8", "python app/review.py accept %s" % sha[:9]))   # this turn's own accept line
        out, said = run(lambda: accept(sha[:9], tr, door))
        chk("A SUPERVISOR WITHOUT THE DOOR'S READING is said as what answered (404 not found), never as no supervisor - nothing kept",
            "answered 404 not found" in said and "no supervisor answers" not in said and "nothing is kept" in said, said)
        srv.shutdown()
        srv.server_close()
        srv = None
        with open(tr, "a", encoding="utf-8") as f:
            f.write(call_line("claude-fable-x", "a9", "python app/review.py accept %s" % sha[:9]))   # this turn's own accept line
        out, said = run(lambda: accept(sha[:9], tr, door))
        chk("NO SUPERVISOR ANSWERING: refused in words - the door read nothing, nothing is kept", "no supervisor answers" in said and "nothing is kept" in said, said)
    finally:
        if srv is not None:
            srv.shutdown()
            srv.server_close()
        shutil.rmtree(tmp, ignore_errors=True)
    print("RESULT:", "ALL PASS" if not fails else "FAIL: " + ", ".join(fails))
    return not fails


def _refused(fn):
    try:
        fn()
    except Refused as ex:
        return str(ex)
    return ""


if __name__ == "__main__":
    if sys.argv[1:2] == ["--selftest"]:
        sys.exit(0 if _selftest() else 1)
    if len(sys.argv) != 3 or sys.argv[1] not in ("accept", "word"):
        print(__doc__)
        sys.exit(2)
    try:
        (accept if sys.argv[1] == "accept" else word)(sys.argv[2], own_transcript())
    except Refused as ex:
        print("refused: %s" % ex)
        sys.exit(1)
