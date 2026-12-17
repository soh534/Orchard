# -*- coding: utf-8 -*-
"""A VALUE KEPT IN MEMORY (2026-10-31, the treemap one day back on live raised "RuntimeError: OrderedDict mutated during iteration"). The server answers every request on its own thread, so whatever a module keeps
between requests is read and written by many threads at once. Each module kept its values by hand - a dict or an OrderedDict, a bound,
an eviction: 25 copies, most without a lock. The world's matrices summed their bytes by walking the dict while another request's thread
added one (that error, the treemap's colour and sizes asked together); wherever a hit was moved to the end after another thread had
evicted it, or two threads evicted the same oldest key, a KeyError waited. Now there is ONE way to keep a value: a Memo - bounded (a count,
a budget of a weight such as bytes, or both), newest last, and safe across threads by construction: every touch of its entries
happens under its own lock, the weight is a running sum (nothing ever walks the entries), and no caller reaches the entries. A build is
never made under that lock (a module that builds once per key keeps its own build lock, whose wait the asking job can cancel).

  m = Memo(cap=None, budget=None, weigh=None)   a count, a budget of weights, or both (A MEMO OF ARRAYS IS BOUNDED BY THEIR BYTES ALONE,
                                2026-10-31: a count below one stack's asks evicted the stack's own entries - every second ask rebuilt it)
  m.get(key, default=None)      the value kept under key (now the newest), else default
  m.put(key, value) -> value    kept as the newest; the oldest leave while the count passes cap or the weight passes budget - never the
                                one just put
  m.pop(key, default=None)      taken out
  m.clear()                     every value out
  len(m), key in m              read without reordering

A KEPT REPLY IS AN ANSWER. A reply kept whole is kept under what it read, and is served again for that key. A refusal inside a reply
(said.py) is born of the moment it was made - a machine that did not answer, a part that could not be made then - and not of what the
reply read, so a reply that holds one is never a fact of its key: kept, it would be served again after its cause is gone. A whole reply
is kept by one way alone, which writes the reply itself and reads its refusals from those bytes:

  r = Replies(cap)
  r.reply(key, make) -> bytes   the reply kept under key, else make()'s value written as JSON - kept only when its bytes hold no refusal,
                                so a reply that holds one is made again at the next ask; nothing is put into it by hand

Run: python memo.py   the rig
"""
import json
import threading
from collections import OrderedDict

import said
import env  # noqa: E402,F401                        # where this process stands: where its starter named it, else a session's own (env.stand_as)

_MISS = object()


class Memo:
    """Values kept between requests: bounded, newest last, one lock around every touch of the entries (see the module's doc)."""
    __slots__ = ("_d", "_w", "_held", "_cap", "_budget", "_weigh", "_lock")

    def __init__(self, cap=None, budget=None, weigh=None):
        if (budget is None) != (weigh is None):
            raise ValueError("a budget is a sum of weights: give both or neither")
        if cap is None and budget is None:
            raise ValueError("a memo is bounded: a count, a budget of weights, or both")
        if cap is not None and int(cap) < 1:
            raise ValueError("a memo keeps at least one value")
        self._d = OrderedDict()
        self._w = {}                                   # key -> its weight (with a budget)
        self._held = 0                                 # the weights' running sum
        self._cap, self._budget, self._weigh = (None if cap is None else int(cap)), budget, weigh
        self._lock = threading.Lock()

    def get(self, key, default=None):
        with self._lock:
            v = self._d.get(key, _MISS)
            if v is _MISS:
                return default
            self._d.move_to_end(key)
            return v

    def put(self, key, value):
        w = self._weigh(value) if self._weigh is not None else 0   # weighed outside the lock
        with self._lock:
            if key in self._d:
                self._held -= self._w.pop(key, 0)
            self._d[key] = value
            self._d.move_to_end(key)
            if self._weigh is not None:
                self._w[key] = w
                self._held += w
            while len(self._d) > 1 and ((self._cap is not None and len(self._d) > self._cap) or (self._budget is not None and self._held > self._budget)):
                k, _v = self._d.popitem(last=False)
                self._held -= self._w.pop(k, 0)
        return value

    def pop(self, key, default=None):
        with self._lock:
            v = self._d.pop(key, _MISS)
            if v is _MISS:
                return default
            self._held -= self._w.pop(key, 0)
            return v

    def clear(self):
        with self._lock:
            self._d.clear()
            self._w.clear()
            self._held = 0

    def __len__(self):
        with self._lock:
            return len(self._d)

    def __contains__(self, key):
        with self._lock:
            return key in self._d

    def _state(self):
        """(keys oldest first, the running weight, the weights' true sum) - the rig's view."""
        with self._lock:
            return list(self._d), self._held, sum(self._w.values())


class Replies:
    """Whole replies kept by what each read: an answer is kept, a reply holding a refusal never is (see A KEPT REPLY IS AN ANSWER above)."""
    __slots__ = ("_m",)

    def __init__(self, cap):
        self._m = Memo(cap)

    def reply(self, key, make):
        body = self._m.get(key)
        if body is None:
            body = json.dumps(make()).encode()
            if said.refusals(body) == 0:
                self._m.put(key, body)
        return body

    def __len__(self):
        return len(self._m)

    def __contains__(self, key):
        return key in self._m


def _selftest():
    fails = []

    def chk(name, cond, note=""):
        print(("PASS " if cond else "FAIL ") + name + ("" if cond else "  " + str(note)))
        if not cond:
            fails.append(name)
    m = Memo(3)
    for k in range(5):
        m.put(k, k * 10)
    m.get(2)
    m.put(5, 50)
    chk("a count bound: the oldest leave first, a hit becomes the newest (2 read, then 5 put: 3 leaves)", m._state()[0] == [4, 2, 5] and m.get(3) is None and m.get(9, "x") == "x", m._state())
    b = Memo(100, budget=10, weigh=lambda v: v)
    b.put("a", 4); b.put("b", 4); b.put("c", 4)
    s1 = b._state()
    b.put("big", 30)
    s2 = b._state()
    chk("a budget of weights: the oldest leave while the running sum passes it; the one just put stays even alone past it; the sum is the kept weights' own",
        s1[0] == ["b", "c"] and s1[1] == 8 and s2[0] == ["big"] and s2[1] == 30 == s2[2], (s1, s2))
    b.put("big", 2)
    chk("a key put again: its old weight leaves the sum, its new one enters", b._state()[1] == 2 == b._state()[2] and b.pop("big") == 2 and b._state()[1] == 0 and len(b) == 0)
    w = Memo(budget=10, weigh=lambda v: v)
    for k in range(400):
        w.put(k, 1 / 64)
    w.put("big", 9)
    chk("a budget alone: as many values as their weights allow, however many (four hundred light ones held at once), the oldest leaving once the weight passes it",
        len(w) == 65 and 0 not in w and 399 in w and "big" in w and abs(w._state()[1] - w._state()[2]) < 1e-9, (len(w), w._state()[1]))
    refused = 0
    for args, kw in (((0,), {}), ((5, 10, None), {}), ((5, None, len), {}), ((), {})):
        try:
            Memo(*args, **kw)
        except ValueError:
            refused += 1
    chk("a memo of nothing, a budget without a weight, a weight without a budget and a memo with no bound are refused", refused == 4)

    # THE HAMMER: many threads putting, reading and taking out at once, as the server's request threads do
    def hammer(touch, threads=16, rounds=4000):
        errs = []

        def run(i):
            try:
                for r in range(rounds):
                    touch(i, r)
            except Exception as ex:                            # the failure is the finding
                errs.append("%s: %s" % (type(ex).__name__, ex))
        import sys
        was = sys.getswitchinterval()
        sys.setswitchinterval(1e-6)                            # threads switch as often as the server's do when numpy releases the lock between steps
        try:
            ts = [threading.Thread(target=run, args=(i,)) for i in range(threads)]
            [t.start() for t in ts]
            [t.join() for t in ts]
        finally:
            sys.setswitchinterval(was)
        return errs
    old = OrderedDict()

    def old_way(i, r):                                         # the hand-kept way the world's matrices used: put, then walk the values for their bytes
        old[(i, r)] = r
        held = sum(v for v in old.values())
        while len(old) > 64:
            old.popitem(last=False)
        return held
    caught = hammer(old_way)
    chk("the hammer catches the old way: an OrderedDict walked while other threads add to it raises (the error of 2026-10-31) - so a pass below means something",
        any("mutated during iteration" in e or "changed size" in e for e in caught), caught[:2])
    mm = Memo(8, budget=40, weigh=lambda v: v % 7)

    def memo_way(i, r):
        k = (i * 7 + r) % 23
        mm.put(k, r)
        mm.get((k + 5) % 23)
        if r % 5 == 0:
            mm.pop((k + 11) % 23)
        if r % 997 == 0:
            mm.clear()
    errs = hammer(memo_way)
    keys, held, true_sum = mm._state()
    chk("the same hammer on a memo: no error in 64,000 touches; the bound holds and the running weight is the kept weights' own sum",
        not errs and len(keys) <= 8 and held == true_sum and held <= 40 + 6, (errs[:2], len(keys), held, true_sum))

    # A KEPT REPLY IS AN ANSWER
    made = []
    answer_now = {"ok": False}

    def make_backtest():                                       # a run whose book's machine answers only once its cause is gone
        made.append(1)
        if answer_now["ok"]:
            return {"trades": 3, "meta": {"book": {"fills": 2}}}
        return {"trades": 3, "meta": {"book": said.refused("the trader machine did not answer")}}
    R = Replies(4)
    r1 = R.reply("run", make_backtest)
    r2 = R.reply("run", make_backtest)
    chk("a reply holding a refusal deep inside is not kept: the next ask makes it again, and says the same while its cause stands",
        len(made) == 2 and "run" not in R and r1 == r2 and said.refusals(r1) == 1, (len(made), len(R)))
    answer_now["ok"] = True
    r3 = R.reply("run", make_backtest)
    r4 = R.reply("run", make_backtest)
    chk("once the cause is gone the answer is made, kept, and served from what was kept: the refusal does not outlive its moment",
        len(made) == 3 and "run" in R and r3 == r4 and said.refusals(r3) == 0 and json.loads(r4)["meta"]["book"] == {"fills": 2}, len(made))
    n0 = len(made)
    R.reply("held", lambda: made.append(1) or {"state": "current", "error": None})
    R.reply("held", lambda: made.append(1) or {"state": "current", "error": None})
    chk("a key error holding nothing is an answer: kept, made once", len(made) == n0 + 1 and "held" in R)
    chk("a whole reply has one way in: Replies offers no put, and holds its replies where no caller reaches",
        not hasattr(Replies, "put") and not hasattr(Replies, "get") and Replies.__slots__ == ("_m",))
    print("RESULT:", "ALL PASS" if not fails else "%d FAIL" % len(fails))
    return not fails


if __name__ == "__main__":
    import sys
    sys.exit(0 if _selftest() else 1)
