# -*- coding: utf-8 -*-
"""数据自迭代层：把固定阈值换成本股自身历史分位。

为什么要有这一层：
  固定阈值（比如"年化波动率>45% 算高波动"）对银行股永远宽松、对次新小盘股永远苛刻，
  同一套阈值跨股票没有可比性。这里改为算该股过去一年同类指标的分布，再取当前值的分位——
  阈值随数据自动调整，同一句话在不同股票上会自动换档，这就是"结论随数据迭代"。
"""
import statistics

WINDOW = 20          # 滚动窗口：20 个交易日 ≈ 1 个月
HIST_MIN = 120       # 至少 120 根日线才做分位，否则退回固定阈值
LOOKBACK = 244       # 用最近一年作为分布样本


def _rolling_vol(closes, n=WINDOW):
    out = []
    for i in range(len(closes)):
        if i < n:
            out.append(None)
            continue
        rets = [closes[k] / closes[k - 1] - 1 for k in range(i - n + 1, i + 1)]
        out.append(statistics.pstdev(rets) * (244 ** 0.5) * 100)
    return out


def _rolling_ret(closes, n=WINDOW):
    return [None if i < n else (closes[i] / closes[i - n] - 1) * 100 for i in range(len(closes))]


def _rolling_ma_dev(closes, fast=20, slow=60):
    out = []
    for i in range(len(closes)):
        if i + 1 < slow:
            out.append(None)
            continue
        f = sum(closes[i - fast + 1:i + 1]) / fast
        s = sum(closes[i - slow + 1:i + 1]) / slow
        out.append(abs(f / s - 1) * 100 if s else None)
    return out


def _rolling_volratio(vols, short=5, long=20):
    out = []
    for i in range(len(vols)):
        if i + 1 < long:
            out.append(None)
            continue
        a = sum(vols[i - short + 1:i + 1]) / short
        b = sum(vols[i - long + 1:i + 1]) / long
        out.append(a / b if b else None)
    return out


def _rolling_dd(closes, n=60):
    out = []
    for i in range(len(closes)):
        if i + 1 < n:
            out.append(None)
            continue
        seg = closes[i - n + 1:i + 1]
        peak, mdd = seg[0], 0.0
        for c in seg:
            peak = max(peak, c)
            mdd = min(mdd, c / peak - 1)
        out.append(mdd * 100)
    return out


def _rsi_series(closes, n=14):
    import indicators as ind
    out = [None] * len(closes)
    for i in range(len(closes)):
        if i + 1 >= n + 1:
            out[i] = ind.rsi(closes[:i + 1], n)
    return out


def _pct(series, value):
    """value 在 series 分布中的分位（0~100）。样本不足返回 None"""
    vals = [x for x in series[-LOOKBACK:] if x is not None]
    if len(vals) < HIST_MIN or value is None:
        return None
    cnt = sum(1 for v in vals if v < value)
    return round(cnt / len(vals) * 100, 1)


def build(bars, snap):
    """返回各指标的历史分位 + 自适应档位；数据不足时 percentile 为 None"""
    closes = [b["close"] for b in bars]
    vols = [b["volume"] for b in bars]
    n = len(bars)

    vol_s = _rolling_vol(closes)
    ret_s = _rolling_ret(closes)
    dev_s = _rolling_ma_dev(closes)
    vr_s = _rolling_volratio(vols)
    dd_s = _rolling_dd(closes)
    rsi_s = _rsi_series(closes)

    cur = {
        "vol": vol_s[-1],
        "ret20": ret_s[-1],
        "ma_dev": dev_s[-1],
        "vol_ratio": vr_s[-1],
        "dd60": dd_s[-1],
        "rsi": rsi_s[-1],
    }
    pct = {k: _pct(s, cur[k]) for k, s in [
        ("vol", vol_s), ("ret20", ret_s), ("ma_dev", dev_s),
        ("vol_ratio", vr_s), ("dd60", dd_s), ("rsi", rsi_s)]}

    enough = all(v is not None for v in pct.values())

    # ---- 自适应档位：优先用分位，缺样本退回固定阈值
    if pct["vol"] is not None:
        vol_level = "高" if pct["vol"] >= 75 else ("低" if pct["vol"] <= 25 else "中")
        vol_basis = f"当前年化波动 {cur['vol']:.1f}%，处于自身一年 {pct['vol']:.0f}% 分位"
    else:
        v = snap.get("vol_annual") or 0
        vol_level = "高" if v >= 45 else ("低" if v <= 25 else "中")
        vol_basis = f"当前年化波动 {v:.1f}%（样本不足，用固定阈值 45%/25%）"

    if pct["vol_ratio"] is not None:
        vr = cur["vol_ratio"]
        vol_sig = "放量" if pct["vol_ratio"] >= 75 else ("缩量" if pct["vol_ratio"] <= 30 else "正常")
        vol_basis2 = f"5/20 日均量比 {vr:.2f}，分位 {pct['vol_ratio']:.0f}%"
    else:
        vr = (snap.get("vol_feat") or {}).get("ratio_5_20")
        vol_sig = "正常" if vr is None else ("放量" if vr > 1.2 else ("缩量" if vr < 0.8 else "正常"))
        vol_basis2 = f"5/20 日均量比 {vr if vr else 0:.2f}（固定阈值 1.2/0.8）"

    if pct["ret20"] is not None:
        ret = cur["ret20"]
        mom_level = "强" if pct["ret20"] >= 70 else ("弱" if pct["ret20"] <= 30 else "中")
        mom_basis = f"近 20 日 {ret:+.2f}%，分位 {pct['ret20']:.0f}%"
    else:
        ret = snap.get("ret20")
        mom_level = "中"
        mom_basis = f"近 20 日 {ret if ret is not None else 0:+.2f}%（样本不足）"

    return {
        "percentiles": pct,
        "current": {k: (round(v, 2) if isinstance(v, float) else v) for k, v in cur.items()},
        "vol_level": vol_level, "vol_basis": vol_basis,
        "volume_signal": vol_sig, "volume_basis": vol_basis2,
        "momentum": mom_level, "momentum_basis": mom_basis,
        "regime": enough,
        "samples": len([x for x in vol_s[-LOOKBACK:] if x is not None]),
        "note": ("已按个股自身一年分布自适应分档" if enough
                 else "历史样本不足，部分指标退回固定阈值"),
    }
