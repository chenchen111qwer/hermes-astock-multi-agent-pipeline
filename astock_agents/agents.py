# -*- coding: utf-8 -*-
"""5 个 Agent 的确定性实现。

要点：
  * 判断全部是写死的阈值/规则，不依赖大模型"自觉"，同一份数据必然同一结论。
  * 每个 Agent 除规定字段外给出 _EVIDENCE（判据实际数值），便于核对。
  * PM_AGENT 三条硬规则用 if/elif 短路实现（不是写在 Prompt 里求模型遵守）。
  * 本地数据只有行情与估值快照，没有财报 → 基本面缺失项一律标 "未知"，
    并在 PM 里计入信息不足惩罚，绝不假装知道。
"""
import indicators as ind

CONF_BUY = 70      # 买入所需置信度
CONF_MIN = 60      # 文档规则2下限
UNKNOWN = "未知"


# ============================================================ Agent 1
def data_agent(snap, quote, sufficiency, cal=None):
    c = snap["close"]
    va = snap["vol_annual"] or 0
    ma20, ma60 = snap["ma20"], snap["ma60"]
    t = 0
    if ma20:
        t += 1 if c > ma20 else -1
    if ma20 and snap["ma20_prev5"]:
        t += 1 if ma20 > snap["ma20_prev5"] else -1
    if ma60:
        t += 1 if c > ma60 else -1
    if snap["ret20"] is not None:
        t += 1 if snap["ret20"] > 3 else (-1 if snap["ret20"] < -3 else 0)
    trend = "上涨" if t >= 2 else ("下跌" if t <= -2 else "震荡")

    r5, r20, rsi = snap["ret5"], snap["ret20"], snap["rsi14"]
    if cal and cal.get("momentum"):
        # 自适应口径：动量档位由本股自身一年分位决定
        mom = cal["momentum"]
        mom_basis = cal["momentum_basis"]
    elif r20 is not None and r5 is not None and rsi is not None:
        if r20 > 5 and r5 > 0 and rsi >= 55:
            mom = "强"
        elif r20 < -5 or rsi < 40 or r5 < -5:
            mom = "弱"
        else:
            mom = "中"
        mom_basis = f"近20日 {r20:+.2f}%（固定阈值 +5%/-5%）"
    else:
        mom = "中"
        mom_basis = "样本不足"

    if cal and cal.get("volume_signal"):
        vol_sig = cal["volume_signal"]
        vol_basis = cal["volume_basis"]
    else:
        ratio = snap["vol_feat"]["ratio_5_20"]
        if ratio is None:
            vol_sig, vol_basis = "正常", "无成交量数据"
        elif ratio > 1.2:
            vol_sig, vol_basis = "放量", f"5/20日均量比 {ratio:.2f}（固定阈值 1.2）"
        elif ratio < 0.8:
            vol_sig, vol_basis = "缩量", f"5/20日均量比 {ratio:.2f}（固定阈值 0.8）"
        else:
            vol_sig, vol_basis = "正常", f"5/20日均量比 {ratio:.2f}"

    if cal and cal.get("vol_level"):
        volatility = cal["vol_level"]
        vola_basis = cal["vol_basis"]
    else:
        volatility = "高" if va >= 45 else ("低" if va <= 25 else "中")
        vola_basis = f"年化波动 {va:.1f}%（固定阈值 45%/25%）"

    pts = 0
    pts += 2 if volatility == "高" else (0 if volatility == "中" else -1)
    pts += 1 if trend == "下跌" else 0
    pts += 1 if (snap["mdd60"] or 0) < -15 else 0
    pts += 1 if mom == "弱" else 0
    pts += 1 if (snap["pos_in_range60"] or 50) < 25 else 0
    if pts >= 4:
        risk_level = "高"
    elif pts <= 0 and trend != "下跌":
        risk_level = "低"
    else:
        risk_level = "中"

    ev = {
        "样本": f"{snap['bars']}根日线  {sufficiency}",
        "收盘": c, "MA20": _r(ma20), "MA60": _r(ma60),
        "近5日%": _r(r5, 2), "近20日%": _r(r20, 2), "近60日%": _r(snap["ret60"], 2),
        "RSI14": _r(rsi, 1),
        "5日/20日均量比": _r(snap["vol_feat"]["ratio_5_20"], 2),
        "年化波动率%": _r(va, 1), "60日最大回撤%": _r(snap["mdd60"], 1),
        "60日区间位置%": _r(snap["pos_in_range60"], 1),
        "口径·动量": mom_basis, "口径·量能": vol_basis, "口径·波动": vola_basis,
    }
    if cal and cal.get("percentiles"):
        p = cal["percentiles"]
        ev["历史分位"] = (f"波动{p['vol']}% 动量{p['ret20']}% 量比{p['vol_ratio']}% "
                         f"回撤{p['dd60']}% RSI{p['rsi']}%")
    return {
        "TREND": trend,
        "MOMENTUM": mom,
        "VOLUME_SIGNAL": vol_sig,
        "VOLATILITY": volatility,
        "RISK_LEVEL": risk_level,
        "_EVIDENCE": ev,
    }


# ============================================================ Agent 2
def tech_agent(snap):
    c = snap["close"]
    ma5, ma10, ma20, ma60 = snap["ma5"], snap["ma10"], snap["ma20"], snap["ma60"]
    if None in (ma5, ma10, ma20, ma60):
        ma_struct = "混乱"
    elif ma5 > ma10 > ma20 > ma60 and snap["ma20_prev5"] and ma20 > snap["ma20_prev5"]:
        ma_struct = "多头"
    elif ma5 < ma10 < ma20 < ma60 and snap["ma20_prev5"] and ma20 < snap["ma20_prev5"]:
        ma_struct = "空头"
    else:
        ma_struct = "混乱"

    if ma_struct == "多头" and c > ma20:
        trend = "多头"
    elif ma_struct == "空头" and c < ma20:
        trend = "空头"
    else:
        trend = "震荡"

    rsi = snap["rsi14"]
    rsi_status = "超买" if (rsi or 0) >= 70 else ("超卖" if (rsi or 100) <= 30 else "中性")

    m = snap["macd"] or {}
    if not m:
        macd_sig = "横盘"
    elif m["dif_prev"] <= m["dea_prev"] and m["dif"] > m["dea"]:
        macd_sig = "金叉"
    elif m["dif_prev"] >= m["dea_prev"] and m["dif"] < m["dea"]:
        macd_sig = "死叉"
    else:
        macd_sig = "横盘"

    pts = 0
    pts += 2 if ma_struct == "多头" else (-2 if ma_struct == "空头" else 0)
    pts += 2 if macd_sig == "金叉" else (-2 if macd_sig == "死叉" else 0)
    pts += 1 if m.get("hist", 0) > 0 else 0
    pts += -1 if rsi_status == "超买" else (1 if rsi_status == "超卖" else 0)

    if rsi_status == "超买" and ma_struct == "多头":
        signal = "观望"
    elif pts >= 1 and rsi_status != "超买":
        signal = "买入"
    elif pts <= -2:
        signal = "卖出"
    else:
        signal = "观望"

    return {
        "TREND": trend,
        "MA_STRUCTURE": ma_struct,
        "RSI_STATUS": rsi_status,
        "MACD_SIGNAL": macd_sig,
        "SIGNAL": signal,
        "_EVIDENCE": {
            "MA5": _r(ma5), "MA10": _r(ma10), "MA20": _r(ma20), "MA60": _r(ma60),
            "MA20方向": "上行" if (snap["ma20_prev5"] and ma20 and ma20 > snap["ma20_prev5"]) else "下行",
            "DIF": _r(m.get("dif"), 3), "DEA": _r(m.get("dea"), 3), "MACD柱": _r(m.get("hist"), 3),
            "MACD柱近5日": [_r(x, 3) for x in (m.get("hist_series") or [])],
            "RSI14": _r(rsi, 1),
            "得分": pts,
        },
    }


# ============================================================ Agent 3
def fund_agent(data):
    """估值/盈利质量/行业地位/财务风险。有财报数据就用真数据，没有就标未知。"""
    q = data["quote"]
    fund = data.get("fundamentals")
    if fund and fund.get("latest"):
        return _fund_real(q, fund)

    pe, pb = q.get("pe_ttm"), q.get("pb")
    if pe is None:
        valuation, note = UNKNOWN, "无市盈率数据"
    elif pe <= 0:
        valuation, note = "高估", f"PE={pe}（亏损），无安全边际"
    elif pe < 10 and (pb is not None and pb < 1.5):
        valuation, note = "低估", f"PE {pe:.1f}、PB {pb:.2f}，绝对估值偏低"
    elif pe > 30 or (pb is not None and pb > 5):
        valuation, note = "高估", f"PE {pe:.1f}、PB {_r(pb, 2)}，绝对估值偏高"
    elif pe > 60:
        valuation, note = "高估", f"PE {pe:.1f}，明显偏高"
    else:
        valuation, note = "合理", f"PE {pe:.1f}、PB {_r(pb, 2)}，绝对估值中性"

    return {
        "VALUATION": valuation,
        "PROFIT_QUALITY": UNKNOWN,
        "INDUSTRY_RANK": UNKNOWN,
        "FINANCIAL_RISK": UNKNOWN,
        "_EVIDENCE": {
            "PE(TTM)": _r(pe, 2), "PB": _r(pb, 2),
            "总市值(亿)": _r(q.get("total_cap"), 0), "流通市值(亿)": _r(q.get("float_cap"), 0),
            "估值说明": note,
            "缺口": "本地无该股财报数据，盈利质量/行业地位/财务风险未判定。"
                    "运行 fetch_data.py 可补齐（ROE/现金流/负债率/同业对比）。",
        },
    }


def _fund_real(q, fund):
    """有财报时的完整基本面判定"""
    f = fund["latest"]
    val = fund.get("valuation") or {}
    peers = fund.get("peers") or []
    board = fund.get("board_name") or "同行业"

    pe = val.get("pe_ttm") if val.get("pe_ttm") is not None else q.get("pe_ttm")
    pb = val.get("pb_mrq") if val.get("pb_mrq") is not None else q.get("pb")
    pe_pct, pb_pct = val.get("pe_pct"), val.get("pb_pct")

    # ---- 估值：优先历史分位，其次绝对档
    if pe is not None and pe <= 0:
        valuation, note = "高估", f"PE={_r(pe, 1)}（亏损），无安全边际"
    elif pe_pct is not None and pb_pct is not None:
        if pe_pct <= 30 and pb_pct <= 40:
            valuation, note = "低估", f"PE {_r(pe,1)} 处自身 {pe_pct:.0f}% 分位、PB {_r(pb,2)} 处 {pb_pct:.0f}% 分位"
        elif pe_pct >= 70 or pb_pct >= 80:
            valuation, note = "高估", f"PE {_r(pe,1)} 处自身 {pe_pct:.0f}% 分位、PB {_r(pb,2)} 处 {pb_pct:.0f}% 分位"
        else:
            valuation, note = "合理", f"PE {_r(pe,1)} 处自身 {pe_pct:.0f}% 分位、PB {_r(pb,2)} 处 {pb_pct:.0f}% 分位"
    elif pe is not None and pe > 30:
        valuation, note = "高估", f"PE {_r(pe,1)}（缺历史分位，用绝对档）"
    elif pe is not None and pe < 10:
        valuation, note = "低估", f"PE {_r(pe,1)}（缺历史分位，用绝对档）"
    else:
        valuation, note = "合理", f"PE {_r(pe,1)}（缺历史分位，用绝对档）"

    roe, npm, gpm = _f(f.get("ROE加权%")), _f(f.get("净利率%")), _f(f.get("毛利率%"))
    rev_yoy, np_yoy = _f(f.get("营收同比%")), _f(f.get("净利同比%"))
    ocf_np, debt, cur_ratio = _f(f.get("经营现金流/净利润")), _f(f.get("资产负债率%")), _f(f.get("流动比率"))

    score = 0
    score += 1 if (roe or 0) >= 15 else (0 if (roe or 0) >= 8 else -1)
    score += 1 if (ocf_np or 0) >= 0.8 else (-1 if (ocf_np if ocf_np is not None else 1) < 0.3 else 0)
    score += 1 if (npm or 0) >= 10 else (-1 if (npm or 0) < 3 else 0)
    score += 1 if (np_yoy or 0) > 0 else (-1 if (np_yoy or 0) < -30 else 0)
    quality = "优" if score >= 3 else ("差" if score <= -1 else "中")

    # ---- 行业地位（同业市值排名）
    rank_note, industry_rank = "同业数据缺失", UNKNOWN
    cap = q.get("total_cap")
    caps = sorted([p["cap"] / 1e8 for p in peers if p.get("cap")], reverse=True)
    if caps and cap:
        pos = sum(1 for x in caps if x > cap) + 1
        top_pct = pos / len(caps) * 100
        industry_rank = "龙头" if top_pct <= 20 else ("中游" if top_pct <= 70 else "末尾")
        rank_note = f"{board} {len(caps)} 家中市值第 {pos} 名（前 {top_pct:.0f}%）"

    # ---- 相对行业估值
    peer_pe = sorted([p["pe"] for p in peers if p.get("pe") and 0 < p["pe"] < 500])
    peer_pb = sorted([p["pb"] for p in peers if p.get("pb") and 0 < p["pb"] < 100])
    med_pe = _median(peer_pe)
    med_pb = _median(peer_pb)
    rel_pe = round((pe / med_pe - 1) * 100, 1) if (pe and med_pe) else None
    rel_pb = round((pb / med_pb - 1) * 100, 1) if (pb and med_pb) else None

    # ---- 财务风险
    pts = 0
    pts += 2 if (debt or 0) > 70 else (0 if (debt or 0) > 45 else -1)
    pts += 1 if (cur_ratio is not None and cur_ratio < 1) else 0
    pts += 1 if (ocf_np is not None and ocf_np < 0.5) else 0
    pts += 1 if (roe is not None and roe < 3) else 0
    pts += 1 if (np_yoy is not None and np_yoy < -30) else 0
    fin_risk = "高" if pts >= 3 else ("低" if pts <= 0 else "中")

    return {
        "VALUATION": valuation,
        "PROFIT_QUALITY": quality,
        "INDUSTRY_RANK": industry_rank,
        "FINANCIAL_RISK": fin_risk,
        "_EVIDENCE": {
            "报告期": f.get("报告期"),
            "PE(TTM)": _r(pe, 1), "PE历史分位%": pe_pct, "PB": _r(pb, 2), "PB历史分位%": pb_pct,
            "估值样本": f"{val.get('sample_days')} 个交易日" + (
                f"（{val['span'][0]}~{val['span'][1]}）" if val.get("span") else ""),
            "ROE(加权)%": _r(roe, 2), "毛利率%": _r(gpm, 1), "净利率%": _r(npm, 1),
            "营收同比%": _r(rev_yoy, 2), "净利同比%": _r(np_yoy, 2),
            "经营现金流/净利润": _r(ocf_np, 2), "资产负债率%": _r(debt, 1), "流动比率": _r(cur_ratio, 2),
            "行业": board, "行业PE中位数": _r(med_pe, 1), "行业PB中位数": _r(med_pb, 2),
            "PE较行业中位%": rel_pe, "PB较行业中位%": rel_pb,
            "行业地位": rank_note, "估值说明": note,
        },
    }


def _median(vals):
    if not vals:
        return None
    s = sorted(vals)
    n = len(s)
    return s[n // 2] if n % 2 else (s[n // 2 - 1] + s[n // 2]) / 2


# ============================================================ Agent 4
def risk_agent(snap, quote, data_a, tech_a, fund_a, events=None):
    name = quote.get("name") or ""
    factors, special = [], "无"

    events = events or []
    recent = events[-3:]
    if recent:
        types = "、".join(f"{e['date'][5:]} {e['type']}" for e in recent)
        factors.append(f"近端出现涨跌停：{types}（涨跌停当日无法自由成交，追高风险显著）")

    if "ST" in name.upper():
        factors.append("简称含ST，有特别处理/退市风险")
        special = "有"
    if (quote.get("volume_hand") or 0) == 0:
        factors.append("当日无成交，疑似停牌")
        special = "有"
    if snap["bars"] < 120:
        factors.append(f"仅{snap['bars']}根日线，历史样本偏短")
    if data_a["VOLATILITY"] == "高":
        factors.append(f"年化波动率{snap['vol_annual']:.0f}%，波动剧烈")
    if (snap["mdd60"] or 0) < -20:
        factors.append(f"60日最大回撤{snap['mdd60']:.0f}%，深度调整")
    if quote.get("pe_ttm") is not None and quote["pe_ttm"] <= 0:
        factors.append("PE为负，公司处于亏损状态")
    price, ld = quote.get("price"), quote.get("limit_down")
    if price and ld and abs(price - ld) < 1e-6:
        factors.append("当日跌停，短期流动性恶化")
    if (quote.get("amplitude") or 0) > 8:
        factors.append(f"当日振幅{quote['amplitude']:.1f}%，多空分歧大")

    amt = (quote.get("amount_wan") or 0) / 1e4
    turnover = quote.get("turnover") or 0
    if amt >= 5:
        liquidity = "好"
    elif amt >= 1:
        liquidity = "中"
    else:
        liquidity = "差"
        factors.append(f"日成交额仅{amt:.2f}亿元，流动性偏弱")
    if turnover and turnover < 0.3:
        factors.append(f"换手率{turnover:.2f}%，筹码锁定但交易清淡")

    pts = 0
    pts += 2 if special == "有" else 0
    pts += {"高": 2, "中": 1, "低": 0}[data_a["RISK_LEVEL"]]
    pts += 1 if data_a["VOLATILITY"] == "高" else 0
    pts += 1 if liquidity == "差" else 0
    pts += 1 if data_a["TREND"] == "下跌" and tech_a["MA_STRUCTURE"] == "空头" else 0
    pts += 1 if fund_a["VALUATION"] == "高估" else 0
    pts += 1 if len(recent) >= 2 else 0      # 连续涨跌停 → 风险加一档
    if pts >= 4 or data_a["RISK_LEVEL"] == "高" or special == "有":
        # 任一子项为高、或存在停牌/退市/ST 类事件，综合必然为高（风险优先，不允许被平均掉）
        risk_level = "高"
    elif pts <= 1:
        risk_level = "低"
    else:
        risk_level = "中"
    if not factors:
        factors.append("未发现显著风险事件")

    return {
        "RISK_LEVEL": risk_level,
        "RISK_FACTORS": factors[:6],
        "LIQUIDITY": liquidity,
        "SPECIAL_RISK": special,
        "_EVIDENCE": {
            "日成交额(亿)": _r(amt, 2), "换手率%": _r(turnover, 2),
            "量比": _r(quote.get("volume_ratio"), 2), "振幅%": _r(quote.get("amplitude"), 2),
            "综合风险分": pts,
        },
    }


# ============================================================ Agent 5
W = {
    ("trend", "上涨"): 10, ("trend", "震荡"): 0, ("trend", "下跌"): -10,
    ("mom", "强"): 6, ("mom", "中"): 0, ("mom", "弱"): -6,
    ("ma", "多头"): 12, ("ma", "混乱"): -2, ("ma", "空头"): -12,
    ("rsi", "超买"): -4, ("rsi", "超卖"): 1, ("rsi", "中性"): 0,
    ("macd", "金叉"): 8, ("macd", "横盘"): 0, ("macd", "死叉"): -8,
    ("sig", "买入"): 5, ("sig", "观望"): 0, ("sig", "卖出"): -10,
    ("val", "低估"): 10, ("val", "合理"): 2, ("val", "高估"): -8,
    ("pq", "优"): 6, ("pq", "中"): 0, ("pq", "差"): -8, ("pq", UNKNOWN): -4,
    ("ir", "龙头"): 5, ("ir", "中游"): 0, ("ir", "末尾"): -4,
    ("fr", "低"): 4, ("fr", "中"): 0, ("fr", "高"): -8, ("fr", UNKNOWN): -4,
    ("rk", "低"): 4, ("rk", "中"): -6, ("rk", "高"): -25,
    ("lq", "好"): 2, ("lq", "中"): 0, ("lq", "差"): -6,
}


def pm_agent(data_a, tech_a, fund_a, risk_a, snap, quote):
    audit = []

    # 规则1：风险高 → 直接不买（短路）。三重校验，任一命中即否决。
    high_src = None
    if risk_a["RISK_LEVEL"] == "高":
        high_src = "Agent4风险控制官"
    elif data_a["RISK_LEVEL"] == "高":
        high_src = "Agent1量化分析(波动/回撤)"
    elif risk_a["SPECIAL_RISK"] == "有":
        high_src = "Agent4特殊风险事件(停牌/退市/ST)"
    if high_src:
        src = high_src
        audit.append(f"规则1触发: {src}判定 RISK_LEVEL=高 → DECISION=不买（短路，跳过评分）")
        for f in risk_a["RISK_FACTORS"]:
            audit.append(f"风险依据: {f}")
        for k in ("年化波动率%", "60日最大回撤%", "60日区间位置%"):
            v = data_a["_EVIDENCE"].get(k)
            if v is not None:
                audit.append(f"数据依据: {k} = {v}")
        return _pm_out("不买", 0,
                       f"{src}判定高风险，按硬规则直接否决，不再评估技术与基本面。",
                       [f"风险：{x}" for x in risk_a["RISK_FACTORS"][:3]],
                       "风险等级为高，买入可能带来不可控回撤，本系统禁止买入。",
                       audit, None)

    parts = [
        ("trend", data_a["TREND"], f"趋势{data_a['TREND']}"),
        ("mom", data_a["MOMENTUM"], f"动量{data_a['MOMENTUM']}"),
        ("ma", tech_a["MA_STRUCTURE"], f"均线{tech_a['MA_STRUCTURE']}"),
        ("rsi", tech_a["RSI_STATUS"], f"RSI{tech_a['RSI_STATUS']}"),
        ("macd", tech_a["MACD_SIGNAL"], f"MACD{tech_a['MACD_SIGNAL']}"),
        ("sig", tech_a["SIGNAL"], f"技术信号{tech_a['SIGNAL']}"),
        ("val", fund_a["VALUATION"], f"估值{fund_a['VALUATION']}"),
        ("pq", fund_a["PROFIT_QUALITY"], f"盈利{fund_a['PROFIT_QUALITY']}"),
        ("ir", fund_a["INDUSTRY_RANK"], f"行业{fund_a['INDUSTRY_RANK']}"),
        ("fr", fund_a["FINANCIAL_RISK"], f"财务风险{fund_a['FINANCIAL_RISK']}"),
        ("rk", risk_a["RISK_LEVEL"], f"风险{risk_a['RISK_LEVEL']}"),
        ("lq", risk_a["LIQUIDITY"], f"流动性{risk_a['LIQUIDITY']}"),
    ]
    score = 50
    for key, val, label in parts:
        d = W.get((key, val), 0)
        score += d
        if d:
            audit.append(f"{label} {d:+d}")

    vs = data_a["VOLUME_SIGNAL"]
    if vs == "放量":
        d = 3 if data_a["TREND"] == "上涨" else -5
        score += d
        audit.append(f"量能放量 {d:+d}")
    elif vs == "缩量" and data_a["TREND"] == "上涨":
        score -= 2
        audit.append("缩量上涨 -2")
    if data_a["VOLATILITY"] == "高":
        score -= 5
        audit.append("高波动 -5")
    elif data_a["VOLATILITY"] == "低":
        score += 2
        audit.append("低波动 +2")
    if risk_a["SPECIAL_RISK"] == "有":
        score -= 10
        audit.append("特殊风险事件 -10")

    conf = max(0, min(99, int(round(score))))

    tech_bull = tech_a["SIGNAL"] == "买入" or tech_a["MA_STRUCTURE"] == "多头"
    tech_bear = tech_a["SIGNAL"] == "卖出" or tech_a["MA_STRUCTURE"] == "空头"
    fund_cheap = fund_a["VALUATION"] == "低估"
    fund_bad = fund_a["VALUATION"] == "高估" or fund_a["PROFIT_QUALITY"] == "差"
    conflict = (tech_bull and fund_bad) or (tech_bear and fund_cheap)
    if conflict:
        audit.append("规则3触发: 技术面与基本面冲突 → DECISION=观望")

    if conflict:
        decision = "观望"
    elif conf < CONF_MIN:
        audit.append(f"规则2触发: 置信度{conf}<{CONF_MIN} → DECISION=观望")
        decision = "观望"
    elif conf < CONF_BUY:
        audit.append(f"置信度{conf} 在 {CONF_MIN}~{CONF_BUY} 之间，审慎档 → 观望")
        decision = "观望"
    else:
        audit.append(f"置信度{conf}≥{CONF_BUY} 且无冲突 → DECISION=买入")
        decision = "买入"

    ranked = sorted(parts, key=lambda p: -abs(W.get((p[0], p[1]), 0)))
    key_factors = [lab for _, _, lab in ranked[:3]]
    missing_lab = [lab for key, lab in (("PROFIT_QUALITY", "盈利质量"), ("INDUSTRY_RANK", "行业地位"),
                                        ("FINANCIAL_RISK", "财务风险"))
                   if fund_a.get(key) == UNKNOWN]
    fund_txt = f"估值{fund_a['VALUATION']}"
    if len(missing_lab) == 3:
        fund_txt += "，盈利质量/行业地位/财务风险均缺数据"
    elif missing_lab:
        fund_txt += f"，{'/'.join(missing_lab)}缺数据"
    else:
        fund_txt += (f"、盈利{fund_a['PROFIT_QUALITY']}、行业{fund_a['INDUSTRY_RANK']}"
                     f"、财务风险{fund_a['FINANCIAL_RISK']}")
    reasoning = (
        f"数据面：{data_a['TREND']}趋势、{data_a['MOMENTUM']}动量、{data_a['VOLUME_SIGNAL']}、{data_a['VOLATILITY']}波动；"
        f"技术面：{tech_a['MA_STRUCTURE']}均线、RSI{tech_a['RSI_STATUS']}、MACD{tech_a['MACD_SIGNAL']}、信号{tech_a['SIGNAL']}；"
        f"基本面：{fund_txt}；"
        f"风险：{risk_a['RISK_LEVEL']}级、流动性{risk_a['LIQUIDITY']}。"
        f"综合得分 {score:.0f}/100（基准50）。"
    )
    return _pm_out(decision, conf, reasoning, key_factors,
                   _risk_warning(risk_a, data_a, fund_a), audit, score)


def _risk_warning(risk_a, data_a, fund_a):
    bits = []
    if risk_a["RISK_LEVEL"] == "中":
        bits.append("存在中等风险")
    if data_a["VOLATILITY"] == "高":
        bits.append("价格波动大")
    if fund_a["VALUATION"] == "高估":
        bits.append("估值偏高")
    if fund_a["PROFIT_QUALITY"] == UNKNOWN:
        bits.append("财报数据缺失")
    if risk_a["LIQUIDITY"] != "好":
        bits.append("成交不够活跃")
    if not bits:
        bits.append("未发现突出风险")
    return "；".join(bits) + "，请自行控制仓位。"


def _pm_out(decision, conf, reasoning, factors, warning, audit, score):
    return {
        "DECISION": decision,
        "CONFIDENCE": conf,
        "REASONING": reasoning,
        "KEY_FACTORS": factors,
        "RISK_WARNING": warning,
        "_AUDIT": audit,
        "_SCORE": score,
    }


def _r(v, n=2):
    if v is None:
        return None
    try:
        return round(float(v), n)
    except (TypeError, ValueError):
        return None


def _f(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return None
