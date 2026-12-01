# -*- coding: utf-8 -*-
"""纯标准库技术指标。输入升序 K 线，输出快照。"""
import math
from statistics import pstdev


def sma(vals, n, i=None):
    if i is None:
        i = len(vals) - 1
    if i + 1 < n:
        return None
    return sum(vals[i - n + 1:i + 1]) / n


def ema_series(vals, n):
    k = 2.0 / (n + 1)
    out, prev = [], None
    for v in vals:
        prev = v if prev is None else v * k + prev * (1 - k)
        out.append(prev)
    return out


def rsi(closes, n=14):
    if len(closes) < n + 1:
        return None
    gains, losses = [], []
    for i in range(1, len(closes)):
        d = closes[i] - closes[i - 1]
        gains.append(max(d, 0.0))
        losses.append(max(-d, 0.0))
    ag, al = sum(gains[:n]) / n, sum(losses[:n]) / n
    series = []
    for i in range(n, len(gains)):
        if i > n:
            ag = (ag * (n - 1) + gains[i]) / n
            al = (al * (n - 1) + losses[i]) / n
        rs = 1e9 if al == 0 else ag / al
        series.append(100 - 100 / (1 + rs))
    return series[-1] if series else None


def macd(closes, fast=12, slow=26, signal=9):
    if len(closes) < slow + signal:
        return None
    ef, es = ema_series(closes, fast), ema_series(closes, slow)
    dif = [a - b for a, b in zip(ef, es)]
    dea = ema_series(dif, signal)
    hist = [(a - b) * 2 for a, b in zip(dif, dea)]
    return {
        "dif": dif[-1], "dea": dea[-1], "hist": hist[-1],
        "dif_prev": dif[-2], "dea_prev": dea[-2], "hist_prev": hist[-2],
        "hist_series": hist[-6:],
    }


def atr(bars, n=14):
    if len(bars) < n + 1:
        return None
    trs = []
    for i in range(1, len(bars)):
        h, l, pc = bars[i]["high"], bars[i]["low"], bars[i - 1]["close"]
        trs.append(max(h - l, abs(h - pc), abs(l - pc)))
    a = sum(trs[:n]) / n
    for t in trs[n:]:
        a = (a * (n - 1) + t) / n
    return a


def ret_pct(closes, n):
    if len(closes) <= n:
        return None
    base = closes[-1 - n]
    return (closes[-1] / base - 1) * 100 if base else None


def max_drawdown(closes, n=60):
    seg = closes[-n:]
    if not seg:
        return None
    peak, mdd = seg[0], 0.0
    for c in seg:
        peak = max(peak, c)
        mdd = min(mdd, c / peak - 1)
    return mdd * 100


def realized_vol(closes, n=20):
    if len(closes) <= n:
        return None
    rets = [closes[i] / closes[i - 1] - 1 for i in range(len(closes) - n, len(closes))]
    return pstdev(rets) * math.sqrt(244) * 100


def volume_features(bars):
    vols = [b["volume"] for b in bars]
    v5 = sum(vols[-5:]) / 5 if len(vols) >= 5 else None
    v20 = sum(vols[-20:]) / 20 if len(vols) >= 20 else None
    v60 = sum(vols[-60:]) / 60 if len(vols) >= 60 else None
    return {
        "v5": v5, "v20": v20, "v60": v60,
        "ratio_5_20": (v5 / v20) if (v5 and v20) else None,
        "ratio_5_60": (v5 / v60) if (v5 and v60) else None,
        "today_vs_v5": (vols[-1] / v5) if v5 else None,
    }


def snapshot(bars):
    closes = [b["close"] for b in bars]
    highs = [b["high"] for b in bars]
    lows = [b["low"] for b in bars]
    last = closes[-1]
    h60, l60 = max(highs[-60:]), min(lows[-60:])
    return {
        "close": last,
        "ma5": sma(closes, 5), "ma10": sma(closes, 10),
        "ma20": sma(closes, 20), "ma60": sma(closes, 60),
        "ma120": sma(closes, 120),
        "ma20_prev5": sma(closes, 20, len(closes) - 6),
        "ma60_prev5": sma(closes, 60, len(closes) - 6),
        "rsi14": rsi(closes, 14),
        "macd": macd(closes),
        "atr14": atr(bars, 14),
        "ret5": ret_pct(closes, 5), "ret20": ret_pct(closes, 20),
        "ret60": ret_pct(closes, 60), "ret120": ret_pct(closes, 120),
        "mdd60": max_drawdown(closes, 60),
        "vol_annual": realized_vol(closes, 20),
        "vol_feat": volume_features(bars),
        "high60": h60, "low60": l60,
        "pos_in_range60": ((last - l60) / (h60 - l60) * 100) if h60 > l60 else 50.0,
        "bars": len(bars),
    }


def sufficiency(snap):
    """数据够不够算指标，如实说明"""
    need = {"MA20": snap["ma20"], "MA60": snap["ma60"], "RSI14": snap["rsi14"],
            "MACD": snap["macd"], "ATR14": snap["atr14"], "20日波动率": snap["vol_annual"]}
    missing = [k for k, v in need.items() if v is None]
    if not missing:
        return f"指标齐全（MA/RSI/MACD/ATR 均可算，样本 {snap['bars']} 根）"
    return f"样本不足，缺失：{'、'.join(missing)}（{snap['bars']} 根日线）"
