"""A REFUSAL INSIDE A REPLY. What it is in the world: an ask the server answered, with a part of the answer refused - a chip it could not
make, a book whose machine did not answer, a broker that said no - while the rest stands; the reply's status is 200 because the rest is an
answer, and the refused part is shown at the pane that asked it, untouched. Its one form is a key `error` holding why; a key `error` holding
nothing (null) is no refusal. A reply's refusals are read from its own bytes, so a reply kept, read back or relayed from the child says the
same as the one first written, whichever version wrote it.

  refused(why)               the refusal put into a reply: {"error": why}
  refusals(body, type)       how many refusals a reply's bytes hold (0 for a reply that is not JSON)

Run: python said.py (rigs)."""
import re
import env  # noqa: E402,F401                        # where this process stands: where its starter named it, else a session's own (env.stand_as)

KEY = "error"
_HELD = re.compile(rb'"' + KEY.encode("ascii") + rb'":(?!\s*null\b)')   # the key, then a value that is not null: a key is the only JSON text followed by a colon, and a quote inside a string is escaped


def refused(why):
    """The refusal put into a reply, beside the parts that stand."""
    return {KEY: why}


def refusals(body, content_type="application/json"):
    """How many refusals a reply's bytes hold: each key `error` with a value. A reply that is not JSON (candles, slots, a page) holds none."""
    if "json" not in (content_type or ""):
        return 0
    return len(_HELD.findall(body))


def _selftest():
    import json
    ok = True

    def chk(name, cond, note=""):
        nonlocal ok
        ok &= bool(cond)
        print(("PASS " if cond else "FAIL ") + name + ("" if cond else " - %r" % (note,)))
    meta = {"rule:a": refused("a while is a line, one of its words and its object"), "rule:b": {"trades": 3}}
    chk("a chip's refusal inside an answer is counted, the chip beside it is not", refusals(json.dumps({"meta": meta}).encode()) == 1)
    chk("the compact and the spaced writing say the same", refusals(json.dumps({"meta": meta}, separators=(",", ":")).encode()) == 1)
    chk("a key error holding nothing is no refusal", refusals(json.dumps({"state": "current", "error": None}).encode()) == 0)
    chk("a refusal holding a record of why is one", refusals(json.dumps({"state": "unknown", "error": {"where": "status", "msg": "x"}}).encode()) == 1)
    chk("the word inside a string is no key: an escaped quote, a longer key, a value", refusals(json.dumps({"note": 'the reply said "error": no', "last_error": "x", "kind": "error"}).encode()) == 0)
    chk("two refused parts are two", refusals(json.dumps([refused("x"), {"b": refused("y")}]).encode()) == 2)
    chk("a reply that is not JSON holds none, whatever its bytes", refusals(b'"error": 1', "application/octet-stream") == 0)
    print("RESULT:", "ALL PASS" if ok else "FAILURES")
    return ok


if __name__ == "__main__":
    raise SystemExit(0 if _selftest() else 1)
