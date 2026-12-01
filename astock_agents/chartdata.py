# -*- coding: utf-8 -*-
"""把 K 线 + 指标序列整理成前端可直接画的数组（Python 算，前端只画）。"""
import indicators as ind


def _ma(closes, n):
    out, s = [], 0.0
    for i, c in enumerate(closes):
        s += c
        if i >= n:
            s -= closes[i - n]
        out.append(round(s / n, 3) if i + 1 >= n else None)
    return out


def _ema(vals, n):
    k = 2.0 / (n + 1)
    out, prev = [], None
    for v in vals:
        prev = v if prev is None else v * k + prev * (1 - k)
        out.append(prev)
    return out


def _macd_series(closes):
    ef, es = _ema(closes, 12), _ema(closes, 26)
    dif = [a - b for a, b in zip(ef, es)]
    dea = _ema(dif, 9)
    hist = [(a - b) * 2 for a, b in zip(dif, dea)]
    return ([round(x, 4) for x in dif], [round(x, 4) for x in dea],
            [round(x, 4) for x in hist])


def _rsi_series(closes, n=14):
    out = [None] * len(closes)
    if len(closes) < n + 1:
        return out
    gains = [max(closes[i] - closes[i - 1], 0.0) for i in range(1, len(closes))]
    losses = [max(closes[i - 1] - closes[i], 0.0) for i in range(1, len(closes))]
    ag, al = sum(gains[:n]) / n, sum(losses[:n]) / n
    for i in range(n, len(gains)):
        if i > n:
            ag = (ag * (n - 1) + gains[i]) / n
            al = (al * (n - 1) + losses[i]) / n
        rs = 1e9 if al == 0 else ag / al
        out[i + 1] = round(100 - 100 / (1 + rs), 2)
    return out


def build(bars, snap, quote):
    closes = [b["close"] for b in bars]
    dif, dea, hist = _macd_series(closes)
    levels = _levels(snap, quote)
    return {
        "dates": [b["date"] for b in bars],
        "open": [b["open"] for b in bars],
        "high": [b["high"] for b in bars],
        "low": [b["low"] for b in bars],
        "close": closes,
        "volume": [b["volume"] for b in bars],
        "ma5": _ma(closes, 5), "ma10": _ma(closes, 10),
        "ma20": _ma(closes, 20), "ma60": _ma(closes, 60),
        "dif": dif, "dea": dea, "hist": hist,
        "rsi": _rsi_series(closes, 14),
        "levels": levels,
        "anomalies": _anomalies(bars, quote.get("limit_pct") or 10.0),
    }


def qc(bars, limit_pct=10.0):
    """数据质检：用**不复权价**对照交易所涨跌停价。

    涨停/跌停是合法行情，记为「事件」；只有实际成交价超出涨跌停价才算「错误」。
    上一版用前复权涨跌幅 > 10% 判错，把两连板误判成数据损坏——所以这里按限价比对。
    """
    errors, events = [], []
    for i in range(1, len(bars)):
        cur, prev = bars[i], bars[i - 1]
        rc, pc = cur.get("raw_close"), prev.get("raw_close")
        if rc and pc:
            up = round(pc * (1 + limit_pct / 100), 2)
            dn = round(pc * (1 - limit_pct / 100), 2)
            st = cur.get("status")
            if st in ("涨停", "跌停") or abs(rc - up) < 0.011 or abs(rc - dn) < 0.011:
                events.append({"date": cur["date"], "type": st or ("涨停" if rc > pc else "跌停"),
                               "pct": cur.get("pct")})
            elif abs(rc / pc - 1) * 100 > limit_pct + 0.5:
                errors.append({"date": cur["date"], "pct": cur.get("pct"),
                               "raw": rc, "prev": pc, "reason": "成交价超出涨跌停区间"})
        else:
            p = cur.get("pct")
            if p is not None and abs(float(p)) > limit_pct + 0.6:
                errors.append({"date": cur["date"], "pct": p,
                               "reason": "仅前复权涨跌幅可用，疑似除权跳空"})
    return {
        "limit_pct": limit_pct,
        "basis": "raw" if (bars and bars[-1].get("raw_close")) else "qfq",
        "errors": errors,
        "events": events,
        "checked": len(bars) - 1,
    }


def _anomalies(bars, limit_pct=10.0):
    """兼容旧调用：只返回错误项"""
    return qc(bars, limit_pct)["errors"]


def _levels(snap, quote):
    """关键价位与风险收益参考（专业投资者最常问的几档）"""
    price = snap["close"]
    atr = snap["atr14"]
    out = {
        "K线收盘": round(price, 2),
        "快照最新价": quote.get("price"),
        "60日最高": round(snap["high60"], 2),
        "60日最低": round(snap["low60"], 2),
        "MA20": _n(snap["ma20"]), "MA60": _n(snap["ma60"]),
        "涨停价": quote.get("limit_up"), "跌停价": quote.get("limit_down"),
        "ATR14": _n(atr),
    }
    if atr:
        out["2ATR止损位"] = round(price - 2 * atr, 2)
        out["2ATR目标位"] = round(price + 2 * atr, 2)
        out["单日波动参考%"] = round(atr / price * 100, 2)
    if snap["ma20"] and snap["ma60"]:
        out["MA20-MA60偏离%"] = round((snap["ma20"] / snap["ma60"] - 1) * 100, 2)
    if quote.get("limit_up") and price:
        out["距涨停%"] = round((quote["limit_up"] / price - 1) * 100, 2)
    return out


def _n(v):
    return None if v is None else round(v, 2)
