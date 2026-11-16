# -*- coding: utf-8 -*-
"""THE COST MODEL: what a strategy's evaluation pays, pure.

  per_share   the commission per share, per side (IBKR Fixed as measured on the paper account: $0.005)
  min         the least commission per order (IBKR: $1.00)
  shares      the order size the chart assumes when it nets a leg (the minimum bites on small orders); a book uses its real quantity
  slip        slippage in DOLLARS per share, per side: a buy fills that much above the model's price, a sell that much below - the next
              trade after a trigger plus the spread; 0 until sim-versus-paper has measured it

A leg net of costs = the slipped entry and exit, two commissions, over the slipped entry; a book's fill carries the slipped price and
its own commission as the fill's fee. The sim's fills pay this model so sim minus paper is the model's error, not the fee."""
import env  # noqa: E402,F401                        # where this process stands: where its starter named it, else a session's own (env.stand_as)
DEFAULT = {"per_share": 0.005, "min": 1.0, "shares": 100, "slip": 0.0}


def parse(text):
    """'0.005/1/100/0' -> the model (per share / min per order / shares / slip in dollars per share)."""
    parts = [p.strip() for p in str(text).split("/")]
    if len(parts) != 4:
        raise ValueError("a cost model is per_share/min/shares/slip, got %r" % text)
    m = {"per_share": float(parts[0]), "min": float(parts[1]), "shares": int(float(parts[2])), "slip": float(parts[3])}
    if m["per_share"] < 0 or m["min"] < 0 or m["shares"] < 1 or m["slip"] < 0:
        raise ValueError("a cost model's numbers are not negative and shares >= 1: %r" % text)
    return m


def text(model):
    """A cost model's one text (parse's inverse): each number in its one form - an integral one an integer, any other its shortest exact form."""
    one = lambda v: str(int(v)) if float(v).is_integer() else repr(float(v))
    return "%s/%s/%d/%s" % (one(model.get("per_share", 0)), one(model.get("min", 0)), int(model.get("shares", 100)), one(model.get("slip", 0)))


def fee(qty, model):
    """The commission on one order of `qty` shares: per share, but never under the minimum."""
    if not model or qty <= 0:
        return 0.0
    return max(float(model.get("min", 0.0)), float(model.get("per_share", 0.0)) * qty)


def fill_price(side, px, model):
    """The model's fill slipped against the trade: a buy pays more, a sell gets less."""
    if not model:
        return px
    s = float(model.get("slip", 0.0))
    return px + s if side == "BUY" else px - s


def net_leg(p0, p1, side, model, shares=None):
    """(net pct, cost in dollars per share) of one leg from p0 to p1: entry and exit slipped against it, two commissions on `shares`
    (the model's when not given), the return over the slipped entry. A short leg is the mirror."""
    q = int(shares or model.get("shares") or 100)
    if side == "short":
        e = fill_price("SELL", p0, model); x = fill_price("BUY", p1, model); gross = (e - x) * q
    else:
        e = fill_price("BUY", p0, model); x = fill_price("SELL", p1, model); gross = (x - e) * q
    fees = 2 * fee(q, model)
    pct = (gross - fees) / (e * q) * 100.0 if e > 0 else 0.0
    return pct, fees / q + 2 * float(model.get("slip", 0.0))


def net_rects(rects, model):
    """The reader's trade rectangles with their pct net of the model and the cost per share beside it; a rectangle without both
    prices (still open at the tape's end with no mark) is left as it is."""
    out = []
    for r in rects:
        if r.get("p0") is None or r.get("p1") is None:
            out.append(r); continue
        pct, cps = net_leg(float(r["p0"]), float(r["p1"]), r.get("side", "long"), model)
        out.append(dict(r, pct=round(pct, 4), cost=round(cps, 4)))
    return out


def _selftest():
    ok = True
    def chk(nm, cond, note=""):
        nonlocal ok
        ok = ok and bool(cond)
        print(("PASS " if cond else "FAIL "), nm, note)
    m = parse("0.005/1/100/0.05")
    chk("parse: per share, min, shares, slip", m == {"per_share": 0.005, "min": 1.0, "shares": 100, "slip": 0.05} and text(m) == "0.005/1/100/0.05", (m, text(m)))
    chk("fee: per share, never under the minimum: 100 sh -> $1.00 (0.50 < 1), 657 sh -> $3.285", fee(100, m) == 1.0 and abs(fee(657, m) - 3.285) < 1e-9)
    chk("fill price: a buy pays the slip, a sell gives it", fill_price("BUY", 100.0, m) == 100.05 and fill_price("SELL", 100.0, m) == 99.95 and fill_price("BUY", 100.0, None) == 100.0)
    pct, cps = net_leg(100.0, 110.0, "long", m)
    chk("a long leg 100 -> 110 on 100 shares: entry 100.05, exit 109.95, gross 990, two $1 commissions -> 988 / 10005 = 9.8751 %; cost 12 c a share",
        abs(pct - 988 / 10005 * 100) < 1e-9 and abs(cps - 0.12) < 1e-9, (pct, cps))
    pct_s, _ = net_leg(110.0, 100.0, "short", m)
    chk("a short leg 110 -> 100 is the mirror: entry 109.95, exit 100.05, gross 990, fees 2 -> 988 / 10995", abs(pct_s - 988 / 10995 * 100) < 1e-9, pct_s)
    pct0, cps0 = net_leg(100.0, 110.0, "long", {"per_share": 0, "min": 0, "shares": 100, "slip": 0})
    chk("a zero model nets nothing: 10 %, no cost", abs(pct0 - 10.0) < 1e-12 and cps0 == 0.0)
    pct_small, _ = net_leg(100.0, 110.0, "long", dict(m, shares=10))
    chk("the minimum bites on a small order: 10 shares pay $1 a side, not 5 c", abs(pct_small - (99.0 - 2.0) / 1000.5 * 100) < 1e-9, pct_small)
    rr = net_rects([{"a": 0, "b": 5, "p0": 100.0, "p1": 110.0, "side": "long", "why": "stop"}, {"a": 6, "b": 9, "p0": 50.0, "p1": None, "why": "open"}], m)
    chk("net_rects: the pct and the cost ride the rectangle; an open one without a mark is left alone", "pct" in rr[0] and abs(rr[0]["pct"] - 988 / 10005 * 100) < 1e-4 and rr[0]["cost"] == 0.12 and "pct" not in rr[1])
    try:
        parse("0.005/1/100"); chk("a short model text is refused", False)
    except ValueError:
        chk("a short model text is refused", True)
    print("RESULT:", "ALL PASS" if ok else "FAILURES")
    return ok


if __name__ == "__main__":
    import sys
    sys.exit(0 if _selftest() else 1)
