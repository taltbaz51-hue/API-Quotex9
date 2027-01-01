"""Exact port of the owner's wakerBlock.js (5 checks). Independent of the other strategies."""


def _clamp(v, lo, hi):
    return min(max(v, lo), hi)


def _atr(cs, n=14):
    tr = [max(c["high"] - c["low"], abs(c["high"] - p["close"]), abs(c["low"] - p["close"])) for p, c in zip(cs, cs[1:])]
    if not tr:
        return 0
    if len(tr) <= n:
        return sum(tr) / len(tr)
    v = sum(tr[:n]) / n
    for x in tr[n:]:
        v = (v * (n - 1) + x) / n
    return v


def _rsi(closes, n=14):
    d = [b - a for a, b in zip(closes, closes[1:])]
    if not d:
        return 50
    g, l = [max(x, 0) for x in d], [max(-x, 0) for x in d]
    k = min(n, len(d))
    ag, al = sum(g[:k]) / k, sum(l[:k]) / k
    for x, y in zip(g[n:], l[n:]):
        ag, al = (ag * (n - 1) + x) / n, (al * (n - 1) + y) / n
    if al == 0:
        return 50 if ag == 0 else 100
    return 100 - 100 / (1 + ag / al)


def _order_block(cs, atr):
    need = max(atr * 1.25, 1e-9)
    for i in range(len(cs) - 2, max(4, len(cs) - 26) - 1, -1):
        imp, ob = cs[i], cs[i - 1]
        if abs(imp["close"] - imp["open"]) < need:
            continue
        up = imp["close"] > imp["open"]
        if up == (ob["close"] >= ob["open"]):
            continue
        return {"way": "CALL" if up else "PUT", "impulse": i,
                "top": max(ob["open"], ob["close"]) if up else ob["high"],
                "bottom": ob["low"] if up else min(ob["open"], ob["close"])}
    return None


def analyze(candles):
    """{'way', 'score', 'rows'} from at least 30 closed candles, else None."""
    if len(candles) < 30:
        return None
    cs = candles
    closes = [c["close"] for c in cs]
    price, atr, rsi = closes[-1], _atr(cs), _rsi(closes)
    prev = closes[-11]
    mom = (price - prev) / prev * 100 if prev else 0
    base, tail = cs[-18:-4], cs[-4:]
    high, low = max(c["high"] for c in base), min(c["low"] for c in base)
    up = any(c["high"] > high or c["close"] > high for c in tail)
    down = any(c["low"] < low or c["close"] < low for c in tail)
    block = _order_block(cs, atr)
    way = "CALL" if up and not down else "PUT" if down and not up else block["way"] if block else "CALL" if mom >= 0 else "PUT"
    call = way == "CALL"
    level = high if call else low
    closed = any(c["close"] > level if call else c["close"] < level for c in tail)
    wicked = any(c["high"] > level if call else c["low"] < level for c in tail)
    top, bottom = (block["top"], block["bottom"]) if block else (high, low)
    after = cs[block["impulse"] + 1:] if block else []
    touched = any(c["low"] <= top and c["high"] >= bottom for c in after)
    near = abs(price - (top if call else bottom)) <= atr * 0.6
    if call:
        r = 1 if 52 <= rsi <= 70 else 0.6 if 45 <= rsi <= 78 else 0.2 if rsi > 78 else 0.1
    else:
        r = 1 if 30 <= rsi <= 48 else 0.6 if 22 <= rsi <= 55 else 0.2 if rsi < 22 else 0.1
    parts = [("أوردر بلوك", 26, (1 if block["way"] == way else 0.35) if block else 0, ""),
             ("كسر الهيكل", 24, 1 if closed else 0.6 if wicked else 0, ""),
             ("إعادة اختبار", 20, 1 if touched else 0.5 if near else 0, ""),
             ("الزخم", 18, _clamp((mom if call else -mom) / 0.3, 0, 1), f"{mom:+.2f}%"),
             ("RSI", 12, r, str(round(rsi)))]
    score = sum(w * s for _, w, s, _ in parts) * 0.92
    return {"way": way, "score": int(_clamp(score, 0, 99) + 0.5),
            "rows": [[n, s >= 0.5, note] for n, _, s, note in parts]}
