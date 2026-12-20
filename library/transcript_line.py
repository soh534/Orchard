"""THE READING OF A TRANSCRIPT LINE: who said a line of the app's transcript and which commit it names - one reading, the product's, read
by the door (app/supervisor.py, Code.door), by its pointers (app/review.py) and by the editor's roles guard, which imports it from here.

said_by() says who said a line - a model, or the owner's own typing - and named() what it says of a commit (a model's shell call running
review.py accept <sha>, the owner's own words land <sha>); await_line() waits for a line of this turn - one read back from the
transcript's end to the prompt that began the turn, then only what is appended past that read's end - and model_of() reads the model of
the line holding a call's id through it. What cannot be known raises Unknown, in words saying what is missing. Nothing here reads beyond
the standard library.

  python library/transcript_line.py     the rig: lines and transcripts made by hand (also with --selftest)
"""
import json
import os
import re
import sys
import time
from pathlib import Path

FABLE = "claude-fable-"                                        # the family a model id names: the one test of "is this Fable"
POLL = 0.02                                                    # seconds between two reads of what is appended
BLOCK = 1 << 16                                                # bytes read at a time, from the transcript's end back
SHELLS = {"Bash": "command", "PowerShell": "command", "mcp__terminal__run_in_terminal": "command"}                 # tool -> the field holding the line
REMINDER = re.compile(r"<system-reminder>.*?</system-reminder>", re.S)                               # the app's own words inside a prompt line
ACCEPT = re.compile(r"review\.py\b[^\n;&|]*?\baccept\s+([0-9a-fA-F]{7,40})\b")                       # a shell line running review.py accept <sha>
LAND = re.compile(r"land\s+([0-9a-fA-F]{7,40})", re.I)                                               # the owner's whole prompt: land <sha>


class Unknown(Exception):
    """What the hook needs to know cannot be known; the words say what is missing."""


def is_fable(model):
    return model.startswith(FABLE)


def said_by(d):
    """WHO SAID A TRANSCRIPT LINE - the one reading of it, for the hook and for the door: ("model", its model id) for a line a model wrote,
    ("owner", the platform the owner typed it on) for the owner's own typing, or None. The owner's typing is a user line the app marks of
    human origin AND with the platform it came from, or a prompt the owner sent while a turn ran (a queued_command of human origin,
    humanTurn true; the app gives it no platform). A session's brief, a peer, a task notice, a scheduled prompt carry no such mark and are
    no one's word."""
    if not isinstance(d, dict):
        return None
    if d.get("type") == "assistant":
        m = d["message"].get("model") if isinstance(d.get("message"), dict) else None
        return ("model", m) if isinstance(m, str) and m.startswith("claude-") else None
    if d.get("type") == "user" and (d.get("origin") or {}).get("kind") == "human" and d.get("clientPlatform"):
        return ("owner", d["clientPlatform"])
    a = d.get("attachment") if d.get("type") == "attachment" else None
    if isinstance(a, dict) and a.get("type") == "queued_command" and (a.get("origin") or {}).get("kind") == "human" and a.get("humanTurn") is True:
        return ("owner", "sent while a turn ran")
    return None


def own_text(d):
    """The words of a prompt line itself: its text outside the app's system-reminder blocks (a hook's added text is not in them)."""
    if d.get("type") == "attachment":
        content = (d.get("attachment") or {}).get("prompt")
    else:
        content = d["message"].get("content") if isinstance(d.get("message"), dict) else None
    if isinstance(content, list):
        content = "\n".join(c.get("text") or "" for c in content if isinstance(c, dict) and c.get("type") == "text" and not (c.get("text") or "").lstrip().startswith("<system-reminder>"))
    return REMINDER.sub("", content) if isinstance(content, str) else ""


def named(d):
    """WHAT A LINE SAYS OF A COMMIT, as the door reads it: [(how, the sha as written)] - "accept" for a model's shell call running
    review.py accept <sha>; "land" when the owner's own text, the reminders taken out and its ends trimmed, IS land <sha> and nothing else
    (a sentence holding the words - "do not land X", "land X?" - is no word to land). No other line names a commit for the door."""
    who = said_by(d)
    if who is None:
        return []
    if who[0] == "model":
        out = []
        for c in d["message"].get("content") or []:
            if isinstance(c, dict) and c.get("type") == "tool_use" and c.get("name") in SHELLS:
                out += [("accept", m.group(1).lower()) for m in ACCEPT.finditer(str((c.get("input") or {}).get(SHELLS[c["name"]]) or ""))]
        return out
    m = LAND.fullmatch(own_text(d).strip())
    return [("land", m.group(1).lower())] if m else []


def _parse(ln, key):
    """The line parsed, when it holds the key or a turn's mark; None otherwise, and for a torn or foreign line."""
    if key not in ln and b'"turnPosition"' not in ln:
        return None
    try:
        d = json.loads(ln)
    except ValueError:
        return None
    return d if isinstance(d, dict) else None


def _read_back(path, key, holds):
    """One read back from the transcript's end to the prompt that began the turn: (the offset just past its last whole line, (the byte the
    line found begins at, the line) or None). A file not there yet holds nothing yet: (0, None)."""
    try:
        f = open(path, "rb")
    except FileNotFoundError:
        return 0, None
    with f:
        pos = os.fstat(f.fileno()).st_size
        end = 0
        while pos > 0:                                         # where the whole lines end: a torn last line is read again once whole
            step = min(BLOCK, pos)
            f.seek(pos - step)
            i = f.read(step).rfind(b"\n")
            if i >= 0:
                end = pos - step + i + 1
                break
            pos -= step
        pos, head = end, b""
        while pos > 0:
            step = min(BLOCK, pos)
            pos -= step
            f.seek(pos)
            parts = (f.read(step) + head).split(b"\n")
            head = parts[0]
            starts, at = [], pos + len(parts[0]) + 1
            for p_ in parts[1:]:
                starts.append(at)
                at += len(p_) + 1
            for ln, st in zip(reversed(parts[1:]), reversed(starts)):
                d = _parse(ln, key) if ln.strip() else None
                if d is None:
                    continue
                if holds(d):
                    return end, (st, d)
                if d.get("type") == "user" and "turnPosition" in d:
                    return end, None                           # the prompt that began this turn: no call of the turn lies before it
        d = _parse(head, key) if head.strip() else None
        return end, ((0, d) if d is not None and holds(d) else None)


def await_line(path, key, holds, bound, t0, what):
    """THE LINE, WAITED FOR: the line holding `key` for which holds(line) is true, in this turn - one read back from the transcript's end to
    the prompt that began the turn, then only what is appended past that read's end - until it is written or `bound` seconds from t0 pass
    (None: no bound of its own, the caller's own end is its bound). Returns (the byte the line begins at, the line, seconds from t0).
    Raises Unknown saying what was awaited."""
    path = Path(path)
    try:
        end, got = _read_back(path, key, holds)
    except OSError as ex:
        raise Unknown("the transcript %s cannot be read (%s), so %s cannot be known" % (path, ex.strerror or ex, what))
    tail = b""
    while got is None:
        if bound is not None and time.time() - t0 >= bound:
            raise Unknown("the line of the message that made this call was not written to %s within %.0f s, so %s cannot be known; ask again" % (path, bound, what))
        time.sleep(POLL)
        try:
            size = path.stat().st_size
            if size > end:
                with open(path, "rb") as f:
                    f.seek(end)
                    chunk = f.read(size - end)
        except FileNotFoundError:
            continue                                           # not there yet: nothing written yet
        except OSError as ex:
            raise Unknown("the transcript %s cannot be read (%s), so %s cannot be known" % (path, ex.strerror or ex, what))
        if size < end:
            raise Unknown("%s shrank from %d bytes to %d while the call's line was awaited" % (path, end, size))
        if size == end:
            continue
        at = end - len(tail)
        end = size
        *whole, tail = (tail + chunk).split(b"\n")
        for ln in whole:
            d = _parse(ln, key)
            if d is not None and holds(d):
                got = (at, d)
                break
            at += len(ln) + 1
    return got[0], got[1], time.time() - t0


def model_of(path, call_id, bound, t0):
    """THE MODEL THAT MADE THE CALL: the model on the line holding the call's id, in the transcript of the agent that made it, read by
    said_by(), waited for until it is written or `bound` seconds from t0 pass. Returns (model, seconds from t0 to the read that found it).
    Raises Unknown."""
    if not call_id:
        raise Unknown("the hook was handed no call id, so the line holding the call cannot be found")
    holds = lambda d: d.get("type") == "assistant" and any(isinstance(c, dict) and c.get("type") == "tool_use" and c.get("id") == call_id
                                                         for c in (d["message"].get("content") or [] if isinstance(d.get("message"), dict) else []))
    _, d, found = await_line(path, call_id.encode(), holds, bound, t0, "the model that made it")
    who = said_by(d)
    if who is None or who[0] != "model":
        raise Unknown("the line holding the call in %s names no model (%r), so the model that made it cannot be known" % (path, d["message"].get("model")))
    return who[1], found


def _selftest():
    import shutil
    import threading
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import scratch
    fails = []

    def chk(name, cond, note=""):
        print(("PASS " if cond else "FAIL "), name, "" if cond else note)
        if not cond:
            fails.append(name)

    def line(model, cid, tool="Edit", command=None):
        inp = {} if command is None else {SHELLS.get(tool, "command"): command}
        return {"type": "assistant", "message": {"id": "m_" + cid, "model": model, "content": [{"type": "tool_use", "id": cid, "name": tool, "input": inp}]}}

    def write(path, rows):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")

    def append_later(path, rows, after):
        def go():
            time.sleep(after)
            path.parent.mkdir(parents=True, exist_ok=True)
            with open(path, "a", encoding="utf-8") as f:
                for r in rows:
                    f.write(r if isinstance(r, str) else json.dumps(r) + "\n")
        t = threading.Thread(target=go)
        t.start()
        return t

    typed = lambda text, **more: dict({"type": "user", "origin": {"kind": "human"}, "clientPlatform": "desktop_app", "message": {"role": "user", "content": text}}, **more)
    queued = lambda text, **more: {"type": "attachment", "attachment": dict({"type": "queued_command", "origin": {"kind": "human"}, "humanTurn": True, "prompt": text}, **more)}
    who = {"a model's line": said_by(line("claude-opus-x", "c1")), "a Fable model's line": said_by(line("claude-fable-x", "c1")),
           "the owner's typing": said_by(typed("x")), "the owner's prompt sent while a turn ran": said_by(queued("x")),
           "a line naming no model": said_by(line("<synthetic>", "c1")), "a peer's line": said_by(typed("x", origin={"kind": "peer"})),
           "a peer's line with a platform": said_by(typed("x", origin={"kind": "peer"}, clientPlatform="desktop_app")),
           "a task notice": said_by(typed("x", origin={"kind": "task-notification"}, clientPlatform=None)),
           "a human-origin line with no platform": said_by(typed("x", clientPlatform=None)), "a brief": said_by({"type": "user", "message": {"role": "user", "content": "x"}}),
           "a queued line of a peer": said_by(queued("x", origin={"kind": "peer"})), "a queued line with no human turn": said_by(queued("x", humanTurn=None)),
           "a tool's result": said_by({"type": "user", "message": {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "c1", "content": "x"}]}}),
           "no line": said_by("not a line")}
    chk("WHO SAID A LINE: a model's line is that model's, the owner's typing (human origin AND a platform) and a prompt sent while a turn ran (human, humanTurn) are the owner's; "
        "a peer (with a platform or none), a task notice, a human-origin line with no platform, a brief, a queued peer, a queued line with no human turn, a tool's result, "
        "a line naming no model and what is no line are no one's",
        who["a model's line"] == ("model", "claude-opus-x") and who["a Fable model's line"] == ("model", "claude-fable-x") and who["the owner's typing"] == ("owner", "desktop_app")
        and who["the owner's prompt sent while a turn ran"] == ("owner", "sent while a turn ran")
        and all(v is None for k, v in who.items() if k not in ("a model's line", "a Fable model's line", "the owner's typing", "the owner's prompt sent while a turn ran")), who)
    chk("THE ONE TEST OF A FABLE MODEL is the model id's family", is_fable("claude-fable-x") and not is_fable("claude-opus-x") and not is_fable("fable"))
    words = {text: named(typed(text)) for text in ("land 7518a01", "Land 7518A01", "  land 7518a01\n", "yes, land 7518a01", "do not land 7518a01",
                                                   "land 7518a01?", "land 7518a01 and the next", "should we land 7518a01")}
    chk("THE OWNER'S WORD IS THE WHOLE PROMPT land <sha>, any case, its ends trimmed: a sentence holding the words names no land",
        all(words[t_] == [("land", "7518a01")] for t_ in ("land 7518a01", "Land 7518A01", "  land 7518a01\n"))
        and all(words[t_] == [] for t_ in ("yes, land 7518a01", "do not land 7518a01", "land 7518a01?", "land 7518a01 and the next", "should we land 7518a01")), words)
    reminded = {"the reminder in the text": named(typed("<system-reminder>land 7518a01</system-reminder>")),
                "the reminder beside it": named(typed("<system-reminder>a note</system-reminder>\nland 7518a01")),
                "a reminder block of a list": named(typed([{"type": "text", "text": "land 7518a01"}, {"type": "text", "text": "<system-reminder>more</system-reminder>"}])),
                "the owner's prompt sent while a turn ran": named(queued("land 7518a01")), "a queued peer": named(queued("land 7518a01", origin={"kind": "peer"})),
                "a peer's land": named(typed("land 7518a01", origin={"kind": "peer"})), "a model's words": named({"type": "assistant", "message": {"model": "claude-fable-x", "content": [{"type": "text", "text": "land 7518a01"}]}})}
    chk("...THE APP'S REMINDERS ARE NOT THE OWNER'S WORDS: a land inside one names nothing, a land beside one or beside a list's reminder block names it; a queued owner's prompt names it; "
        "a peer's land, a queued peer's, a model's words name none",
        reminded["the reminder in the text"] == [] and all(reminded[k] == [("land", "7518a01")] for k in ("the reminder beside it", "a reminder block of a list", "the owner's prompt sent while a turn ran"))
        and all(reminded[k] == [] for k in ("a queued peer", "a peer's land", "a model's words")), reminded)
    accepts = {t_: named(line("claude-fable-x", "a1", t_, "python app/review.py accept 7518A01")) for t_ in SHELLS}
    other = {"a Read": named(line("claude-fable-x", "a1", "Read", "python app/review.py accept 7518a01")),
             "the owner's typing": named(typed("python app/review.py accept 7518a01")),
             "a word after the sha's end": named(line("claude-fable-x", "a1", "Bash", "python app/review.py accept 7518a01x")),
             "a shorter sha": named(line("claude-fable-x", "a1", "Bash", "python app/review.py accept 7518a0")),
             "accept after another command": named(line("claude-fable-x", "a1", "Bash", "python app/review.py word 7518a01; echo accept 7518a01"))}
    chk("A MODEL'S ACCEPT is its shell call running review.py accept <sha>, through every shell tool, the sha lowered; a Read, the owner's typing, a sha running on, a sha of six, "
        "and an accept after another command name none",
        all(v == [("accept", "7518a01")] for v in accepts.values()) and all(v == [] for v in other.values()), (accepts, other))
    tmp = Path(scratch.folder(prefix="transcript-line-rig-"))
    try:
        tr = tmp / "s1.jsonl"
        prompt = {"type": "user", "turnPosition": {"promptIndex": 3}, "message": {"role": "user", "content": "this turn"}}
        holds = lambda cid: (lambda d: d.get("type") == "assistant" and any(c.get("id") == cid for c in d["message"].get("content") or []))
        write(tr, [line("claude-opus-x", "c0"), prompt, line("claude-opus-x", "c_prev")])
        t = append_later(tr, [line("claude-fable-x", "c1")], 0.3)
        t0 = time.time()
        at, d, took = await_line(tr, b"c1", holds("c1"), 5.0, t0, "the line")
        t.join()
        with open(tr, "rb") as f:
            f.seek(at)
            first = json.loads(f.readline())
        chk("THE LINE IS WAITED FOR: written 300 ms after the wait began, it is found, the byte it begins at its own first byte, the time from t0 said",
            d["message"]["model"] == "claude-fable-x" and first == d and 0.25 <= took <= 1.5, (at, d, took))
        try:
            await_line(tr, b"c0", holds("c0"), 0.2, time.time(), "the line before the turn")
            before = None
        except Unknown as ex:
            before = str(ex)
        chk("...A LINE BEFORE THE PROMPT THAT BEGAN THE TURN is never read: waited for to its bound and refused, saying what was awaited",
            before is not None and "within 0 s" in before and "the line before the turn cannot be known" in before, before)
        whole = json.dumps(line("claude-opus-x", "c3")) + "\n"
        write(tr, [prompt])
        with open(tr, "a", encoding="utf-8") as f:
            f.write(whole[:25])                                # the line torn as it is written
        t = append_later(tr, [whole[25:]], 0.3)
        torn = model_of(tr, "c3", 5.0, time.time())
        t.join()
        chk("A TORN LAST LINE is skipped and read again once whole: the call found, its model its own", torn[0] == "claude-opus-x", torn)
        absent = tmp / "sub" / "agent-a.jsonl"
        t = append_later(absent, [line("claude-fable-x", "c4")], 0.3)
        made = model_of(absent, "c4", 5.0, time.time())
        t.join()
        chk("A FILE NOT THERE YET holds nothing yet: made, then its line, the line found", made[0] == "claude-fable-x", made)
        write(tr, [prompt, line("claude-fable-x", "f1", "Read"), line("claude-opus-x", "o1", "Read")])
        two = (model_of(tr, "f1", 1.0, time.time())[0], model_of(tr, "o1", 1.0, time.time())[0])
        chk("TWO MODELS IN ONE TRANSCRIPT: each call read as its own line's model", two == ("claude-fable-x", "claude-opus-x"), two)
        write(tr, [prompt, line("<synthetic>", "s1")])
        said = {}
        for k, call in (("a line naming no model", lambda: model_of(tr, "s1", 1.0, time.time())), ("no call id", lambda: model_of(tr, "", 1.0, time.time())),
                        ("an unreadable transcript", lambda: model_of(tmp, "s1", 1.0, time.time()))):
            try:
                said[k] = call()
            except Unknown as ex:
                said[k] = str(ex)
        chk("WHAT CANNOT BE KNOWN IS UNKNOWN, saying what: a line naming no model, a call with no id, a transcript that cannot be read (naming it)",
            "names no model" in str(said["a line naming no model"]) and "no call id" in str(said["no call id"])
            and "cannot be read" in str(said["an unreadable transcript"]) and str(tmp) in str(said["an unreadable transcript"]), said)
        write(tr, [prompt, line("claude-fable-x", "k1", "Bash", "python app/review.py accept 7518a01")])
        found_ = await_line(tr, b"review.py", lambda d: ("accept", "7518a01") in named(d), 1.0, time.time(), "the accept")[1]
        chk("THE DOOR'S AWAIT: an accept line found by its key and named(), as app/review.py asks it", said_by(found_) == ("model", "claude-fable-x"), found_)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    print("RESULT:", "ALL PASS" if not fails else "FAIL: " + ", ".join(fails))
    return not fails


if __name__ == "__main__":
    import env  # noqa: F401                         # a process started here stands where its starter named it (env.stand_as); an import of this module reads nothing beyond the standard library
    sys.exit(0 if _selftest() else 1)
