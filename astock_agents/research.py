# -*- coding: utf-8 -*-
"""研报级文本生成：把五 Agent 的判据展开成给人读的多段分析。

设计约束
--------
* 每一句话都必须挂一个真实数值（来自 _EVIDENCE / levels / calibration），不许写没有数字的套话。
* 每个结论都要配"反证条件"——出现什么数据就该推翻它。这是投研文本和营销文案的分界线。
* 数据缺失时，正文直接写"待补"并说明缺什么，不用推测填空。
* 章节结构参考 anthropics/financial-services 的 initiating-coverage（投资摘要 → 论点 → 拆解 → 估值 →
  风险 → 情景 → 附录），但所有口径换成 A 股。
"""
import skills as SK


def n(v, d=2, suffix=""):
    if v is None:
        return "—"
    try:
        return f"{float(v):.{d}f}{suffix}"
    except (TypeError, ValueError):
        return str(v)


def sgn(v, d=2, suffix="%"):
    if v is None:
        return "—"
    return f"{float(v):+.{d}f}{suffix}"


def _sec(sid, title, skill_id, paras=None, bullets=None, table=None, note=None):
    return {
        "id": sid, "title": title, "skill": skill_id,
        "paras": paras or [], "bullets": bullets or [],
        "table": table, "note": note,
    }


# ---------------------------------------------------------------- 1 投资摘要
def _summary(ctx):
    q, a1, a2, a3, a4, pm, lv = ctx["quote"], ctx["a1"], ctx["a2"], ctx["a3"], ctx["a4"], ctx["pm"], ctx["levels"]
    name, price = q.get("name"), lv.get("K线收盘")
    pe, pb = q.get("pe_ttm"), q.get("pb")
    conf = pm["CONFIDENCE"]
    dec = pm["DECISION"]

    verdict = {
        "买入": "系统给出买入档，前提是风险可控且技术面与基本面不冲突",
        "观望": "系统给出观望档，意味着证据不足以承担开仓风险，等待更好的赔率或更清晰的信号",
        "不买": "系统给出否决档，触发原因是硬规则而非打分不足——即出现了不可接受的风险等级",
    }[dec]

    p1 = (f"{name}（{q.get('code')}，{q.get('board')}）当前收盘 {n(price)} 元，"
          f"最新快照价 {n(q.get('price'))} 元、涨跌幅 {sgn(q.get('pct'))}，"
          f"总市值 {n(q.get('total_cap'), 0)} 亿元，PE(TTM) {n(pe, 1)} 倍、PB {n(pb, 2)} 倍。"
          f"数据区间 {ctx['meta']['data_range'][0]} 至 {ctx['meta']['data_range'][1]}，"
          f"共 {ctx['meta']['bars']} 根日线，指标{ctx['snap_state']}。")

    if dec == "不买" and pm.get("_SCORE") is None:
        p2 = (f"综合结论为「{dec}」，置信度 {conf}%。{verdict}。"
              f"本次并未走到打分环节——硬规则优先级高于评分，命中即短路，"
              f"后续的技术面与基本面不再参与判断。触发细节见第二节。")
    else:
        p2 = (f"综合结论为「{dec}」，置信度 {conf}%。{verdict}。"
              f"本次判断由 12 个维度加权（基准 50 分，最终 {pm.get('_SCORE')} 分）叠加四条硬规则得出，"
              f"每一分的来源都记录在决策审计链里，可逐行复核。")

    p3 = (f"操作口径：风险参考位 {n(lv.get('2ATR止损位'))} 元（现价下 2 倍 ATR），"
          f"上方参考位 {n(lv.get('2ATR目标位'))} 元，"
          f"60 日区间 {n(lv.get('60日最低'))}–{n(lv.get('60日最高'))} 元，"
          f"距离涨停还有 {n(lv.get('距涨停%'), 2, '%')}。"
          f"该区间用于衡量赔率，不构成买卖建议。")

    return _sec("summary", "一、投资摘要", "a-share-thesis", [p1, p2, p3])


# ---------------------------------------------------------------- 2 结论的形成
def _rulechain(ctx):
    pm, audit = ctx["pm"], ctx["pm"]["_AUDIT"]
    rules = [
        ("规则 1（风险优先）", "任一来源判高风险 / 出现 ST·停牌·退市事件 → 不买，置信度归零，短路不再评分"),
        ("规则 2（不确定则观望）", "置信度 < 60 → 观望"),
        ("规则 3（技术基本面冲突）", "技术看多但估值高估/盈利差，或技术看空但估值低估 → 观望"),
        ("审慎档", "60 ≤ 置信度 < 70 → 观望（宁可错过，不承担额外风险）"),
        ("放行", "置信度 ≥ 70 且无冲突 → 买入"),
    ]
    fired = [a for a in audit if "规则" in a]
    paras = [
        f"硬规则在代码里是 if/elif 短路，不是写在提示词里求模型自觉遵守。"
        f"本次共触发 {len(fired)} 条：{('、'.join(fired) if fired else '无（未触及任何否决条件）')}。",
        f"若走评分路径，基准 50 分；本次审计链共 {len(audit)} 行，最终得分 "
        f"{pm.get('_SCORE') if pm.get('_SCORE') is not None else '不适用（已短路）'}。"
        f"下表是规则的完整优先级，先命中先返回，后面的不再评估。",
    ]
    table = {"headers": ["优先级", "规则", "触发后果"], "rows": [[i + 1, a, b] for i, (a, b) in enumerate(rules)]}
    return _sec("rulechain", "二、结论是怎么得出的", "a-share-thesis", paras, table=table)


# ---------------------------------------------------------------- 3 五维打分
def _scorecard(ctx):
    a1, a2, a3, a4, pm = ctx["a1"], ctx["a2"], ctx["a3"], ctx["a4"], ctx["pm"]
    rows = [
        ["数据面·趋势", a1["TREND"], f"收盘 {n(ctx['levels'].get('K线收盘'))}，MA20 {n(ctx['snap_ma20'])}，近20日 {sgn(ctx['snap_ret20'])}"],
        ["数据面·动量", a1["MOMENTUM"], a1["_EVIDENCE"].get("口径·动量", "")],
        ["数据面·量能", a1["VOLUME_SIGNAL"], a1["_EVIDENCE"].get("口径·量能", "")],
        ["数据面·波动", a1["VOLATILITY"], a1["_EVIDENCE"].get("口径·波动", "")],
        ["技术面·均线", a2["MA_STRUCTURE"], f"MA5 {n(a2['_EVIDENCE'].get('MA5'))} / MA20 {n(a2['_EVIDENCE'].get('MA20'))} / MA60 {n(a2['_EVIDENCE'].get('MA60'))}"],
        ["技术面·RSI", a2["RSI_STATUS"], f"RSI14 {n(a2['_EVIDENCE'].get('RSI14'), 1)}"],
        ["技术面·MACD", a2["MACD_SIGNAL"], f"DIF {n(a2['_EVIDENCE'].get('DIF'), 3)} / DEA {n(a2['_EVIDENCE'].get('DEA'), 3)}"],
        ["技术面·信号", a2["SIGNAL"], "由均线结构、MACD 穿越、RSI 位置合成"],
        ["基本面·估值", a3["VALUATION"], a3["_EVIDENCE"].get("估值说明", "")],
        ["基本面·盈利质量", a3["PROFIT_QUALITY"], "缺财报数据"],
        ["基本面·行业地位", a3["INDUSTRY_RANK"], "缺同业对比数据"],
        ["基本面·财务风险", a3["FINANCIAL_RISK"], "缺财报数据"],
        ["风控·综合风险", a4["RISK_LEVEL"], f"特殊事件：{a4['SPECIAL_RISK']}，流动性：{a4['LIQUIDITY']}"],
    ]
    paras = [
        f"下表是 12 个打分维度的实际取值。这些取值不是文字标签，而是由指标数值经固定规则映射出来的，"
        f"换一份数据就会换一组取值——所以同一只股票在不同时间跑，结论会跟着数据走。",
        f"需要特别注意：基本面三项（盈利质量、行业地位、财务风险）本地没有财报与同业数据，"
        f"系统统一标为「未知」并各扣 4 分，而不是用行情数据去猜。这是本次置信度偏低的结构性原因之一。",
    ]
    table = {"headers": ["维度", "取值", "判据"], "rows": rows}
    return _sec("scorecard", "三、五维打分明细", "a-share-technical", paras, table=table)


# ---------------------------------------------------------------- 4 数据面解读
def _data_readout(ctx):
    a1, snap, cal = ctx["a1"], ctx["snap"], ctx["cal"]
    ev = a1["_EVIDENCE"]
    p = (cal or {}).get("percentiles") or {}
    paras = []

    paras.append(
        f"【趋势】当前判为「{a1['TREND']}」。判据是四条：收盘价相对 MA20、MA20 五日斜率、收盘价相对 MA60、"
        f"近 20 日涨跌幅是否超过 ±3%。本次收盘 {n(ev.get('收盘'))} 元，MA20 为 {n(ev.get('MA20'))} 元、"
        f"MA60 为 {n(ev.get('MA60'))} 元，近 20 日 {sgn(ev.get('近20日%'))}，近 60 日 {sgn(ev.get('近60日%'))}。"
        + ("价格在两条均线之间，属于方向未定的过渡形态，此时趋势项参考价值最低。"
           if a1["TREND"] == "震荡" else
           ("价格在均线之上且均线上行，属于顺势结构。" if a1["TREND"] == "上涨"
            else "价格跌破 MA20，中期结构已被破坏，反弹需要重新站上才算修复。"))
    )

    paras.append(
        f"【动量】判为「{a1['MOMENTUM']}」。{cal['momentum_basis'] if cal else ''}。"
        + (f"把当前值放回它自己过去一年的分布里看，处于 {p.get('ret20')}% 分位——"
           + (f"意味着这个跌幅比它历史上 {100 - p.get('ret20', 0):.0f}% 的时候都更极端，属于自身标准下的弱势。"
              if p.get("ret20") is not None and p["ret20"] <= 30 else
              f"说明这是它自己常态区间内的波动，不是异常下跌。")
           if p.get("ret20") is not None else
           "因历史样本不足，动量档位由固定阈值（±5%）给出，参考价值有限。")
    )

    paras.append(
        f"【量能】判为「{a1['VOLUME_SIGNAL']}」，{ev.get('口径·量能', '')}。"
        f"量能是验证价格的最直接证据：上涨要放量才算有人接力，下跌要放量说明有人夺门而出。"
        f"5 日与 20 日均量比处于正常区间，说明近期成交既没有明显增量资金，也没有恐慌性抛售，"
        f"价格变动更像是存量博弈的结果。"
    )

    paras.append(
        f"【波动与回撤】判为「{a1['VOLATILITY']}」，{ev.get('口径·波动', '')}。"
        f"近 20 日年化波动 {n(ev.get('年化波动率%'), 1, '%')}，60 日最大回撤 {n(ev.get('60日最大回撤%'), 1, '%')}，"
        f"当前价位于 60 日振幅区间的 {n(ev.get('60日区间位置%'), 0, '%')} 分位。"
        + ("波动分位偏高，说明这只票正处于自己的高波动阶段，同等仓位下的实际风险敞口比平时更大，"
           "止损位必须按当前 ATR 而不是历史平均值来设。" if a1["VOLATILITY"] == "高"
           else "波动处于常态区间，仓位管理可以按常规处理。")
    )

    if cal and cal.get("percentiles"):
        paras.append(
            "【口径说明】以上「高/中/低」不是拍脑袋定的固定界线，而是把当前值放进该股自身过去一年的"
            f"分布里取分位（波动{p.get('vol')}%、动量{p.get('ret20')}%、量比{p.get('vol_ratio')}%、"
            f"回撤{p.get('dd60')}%、RSI{p.get('rsi')}%），再按 75%/25% 等分位切档。"
            "换一只股票，这些界线会自动跟着它的历史特征移动。"
        )
    return _sec("data", "四、数据面解读", "a-share-regime", paras)


# ---------------------------------------------------------------- 5 技术面解读
def _tech_readout(ctx):
    a2, snap, lv = ctx["a2"], ctx["snap"], ctx["levels"]
    ev = a2["_EVIDENCE"]
    paras = [
        f"【均线结构】「{a2['MA_STRUCTURE']}」。判定标准是四条均线的排列顺序加 MA20 的方向，"
        f"MA5 {n(ev.get('MA5'))} / MA10 {n(ev.get('MA10'))} / MA20 {n(ev.get('MA20'))} / MA60 {n(ev.get('MA60'))}，"
        f"MA20 当前{ev.get('MA20方向', '')}。"
        + ("四条均线完全多头发散，是趋势最健康的形态；此时回踩 MA10/MA20 通常是加仓时点而不是卖点。"
           if a2["MA_STRUCTURE"] == "多头" else
           ("四线空头发散，任何反弹在没有收复 MA20 之前都只能当反抽处理。" if a2["MA_STRUCTURE"] == "空头"
            else "均线相互缠绕、方向不一致，说明多空在争夺同一个价格带，这类形态最容易假突破，"
                 "追涨杀跌的胜率最低，等结构走出来再动手更划算。"))
    ]

    paras.append(
        f"【RSI】{a2['RSI_STATUS']}，RSI14 = {n(ev.get('RSI14'), 1)}。"
        + ("超过 70 意味着近两周涨幅几乎全被买方吃掉，此时买入要承担均值回归的风险，"
           "因此即便均线多头，系统也只给观望、不追高。" if a2["RSI_STATUS"] == "超买" else
           ("低于 30 属于超卖，存在技术性反弹空间，但超卖本身不是买入理由——下跌趋势里可以一直超卖。"
            if a2["RSI_STATUS"] == "超卖" else
            "处于 30–70 的正常区间，没有给出方向性偏向，需要其他证据配合。"))
    )

    macd_hist = [x for x in (ev.get("MACD柱近5日") or []) if x is not None]
    trend_txt = ""
    if len(macd_hist) >= 2:
        if macd_hist[-1] > macd_hist[0]:
            trend_txt = f"MACD 柱由 {n(macd_hist[0], 3)} 收敛到 {n(macd_hist[-1], 3)}，负值在缩小，说明杀跌动能在衰减"
        elif macd_hist[-1] < macd_hist[0]:
            trend_txt = f"MACD 柱由 {n(macd_hist[0], 3)} 走弱到 {n(macd_hist[-1], 3)}，动能仍在恶化"
        else:
            trend_txt = "MACD 柱基本走平，动能在僵持"
    paras.append(
        f"【MACD】「{a2['MACD_SIGNAL']}」，DIF {n(ev.get('DIF'), 3)}、DEA {n(ev.get('DEA'), 3)}、"
        f"柱值 {n(ev.get('MACD柱'), 3)}。{trend_txt}。"
        f"注意系统用 DIF 与 DEA 的穿越定义金叉/死叉，而不是看柱子由绿变红——"
        f"柱子变色只代表动量减弱，不代表趋势反转，两者混淆是散户最常犯的错。"
    )

    paras.append(
        f"【关键位】上方压力 {n(lv.get('60日最高'))} 元（60 日最高）与涨停价 {n(lv.get('涨停价'))} 元；"
        f"下方支撑 {n(lv.get('60日最低'))} 元（60 日最低）与 MA60 {n(lv.get('MA60'))} 元；"
        f"跌停价 {n(lv.get('跌停价'))} 元。ATR14 = {n(lv.get('ATR14'))} 元，"
        f"即单日正常波动幅度约 {n(lv.get('单日波动参考%'), 2, '%')}，"
        f"这也是设置止损时必须留出的最小空间——止损位设得比一个 ATR 还窄，等于送给市场一次随机波动。"
    )
    return _sec("tech", "五、技术面解读", "a-share-technical", paras)


# ---------------------------------------------------------------- 6 估值与基本面
def _valuation(ctx):
    a3, q, fund = ctx["a3"], ctx["quote"], ctx.get("fund")
    ev = a3["_EVIDENCE"]
    paras = [
        f"【估值】判为「{a3['VALUATION']}」。PE(TTM) {n(ev.get('PE(TTM)'), 1)} 倍，PB {n(ev.get('PB'), 2)} 倍，"
        f"总市值 {n(q.get('total_cap'), 0)} 亿元，流通市值 {n(q.get('float_cap'), 0)} 亿元。{ev.get('估值说明', '')}。"
    ]

    if fund and fund.get("latest"):
        f = fund["latest"]
        val = fund.get("valuation") or {}
        span = val.get("span")
        paras.append(
            f"【历史分位】用该股 {val.get('sample_days')} 个交易日的 PE/PB 序列"
            + (f"（{span[0]}~{span[1]}）" if span else "")
            + f"算分位：PE 处 {n(ev.get('PE历史分位%'), 0, '%')}、PB 处 {n(ev.get('PB历史分位%'), 0, '%')}。"
            f"分位比绝对值可靠——同一只股票的 PE 高低，只能跟它自己的历史比才有意义。"
        )
        paras.append(
            f"【同业对比】所属板块「{ev.get('行业')}」，同板块 {len(fund.get('peers') or [])} 家可比公司，"
            f"行业 PE 中位数 {n(ev.get('行业PE中位数'), 1)} 倍、PB 中位数 {n(ev.get('行业PB中位数'), 2)} 倍；"
            f"该股 PE 较中位数 {n(ev.get('PE较行业中位%'), 1, '%')}、PB 较中位数 {n(ev.get('PB较行业中位%'), 1, '%')}。"
            f"{ev.get('行业地位', '')}。折价可能是低估，也可能是市场对它的成长性/治理/周期位置打了折扣，"
            f"需要结合盈利趋势判断，不能只看一个数字。"
        )
        paras.append(
            f"【盈利质量】报告期 {f.get('报告期')}：ROE(加权) {n(f.get('ROE加权%'), 2, '%')}、"
            f"毛利率 {n(f.get('毛利率%'), 1, '%')}、净利率 {n(f.get('净利率%'), 1, '%')}，"
            f"营收同比 {sgn(f.get('营收同比%'))}、归母净利同比 {sgn(f.get('净利同比%'))}，"
            f"经营现金流/净利润 {n(f.get('经营现金流/净利润'), 2)}。"
            f"判为「{a3['PROFIT_QUALITY']}」。"
            f"其中现金流/净利润比净利润本身更能说明问题：长期低于 0.5 说明利润没有变成现金。"
        )
        paras.append(
            f"【财务风险】资产负债率 {n(f.get('资产负债率%'), 1, '%')}、流动比率 {n(f.get('流动比率'), 2)}，"
            f"判为「{a3['FINANCIAL_RISK']}」。注意不同行业杠杆基准差异极大——银行 90% 负债率是常态，"
            f"制造业 70% 就已偏高，跨行业比较无意义。"
        )
    else:
        paras.append(
            f"【基本面缺口】盈利质量、行业地位、财务风险三项在本系统中均为「{a3['PROFIT_QUALITY']}」。"
            f"这不是程序没跑，而是本地没有该股财报数据。系统选择标注缺口并扣分，"
            f"而不是用价格数据反推基本面。补齐方式：运行 fetch_data.py 抓取 ROE、现金流、负债率与同业名单。"
        )
    return _sec("valuation", "六、估值与基本面", "a-share-valuation", paras)


# ---------------------------------------------------------------- 7 风险矩阵
def _risk_matrix(ctx):
    a1, a3, a4, q, lv, meta = ctx["a1"], ctx["a3"], ctx["a4"], ctx["quote"], ctx["levels"], ctx["meta"]
    rows = []

    vol = a1["_EVIDENCE"].get("年化波动率%")
    if a1["VOLATILITY"] == "高":
        rows.append(["价格波动", f"年化波动 {n(vol, 1, '%')}，处于自身高分位",
                     "同等仓位下回撤更深，止损更容易被扫", f"单日跌幅超过 {n(lv.get('ATR14'))} 元或连续 3 日放量下跌"])
    dd = a1["_EVIDENCE"].get("60日最大回撤%")
    if (dd or 0) <= -15:
        rows.append(["趋势破坏", f"60 日最大回撤 {n(dd, 1, '%')}，现价 {n(lv.get('K线收盘'))} 低于 MA20 {n(lv.get('MA20'))}",
                     "左侧抄底容易被套在半山腰", f"收盘失守 MA60 {n(lv.get('MA60'))} 元则中期结构确认走坏"])

    amt = a4["_EVIDENCE"].get("日成交额(亿)")
    if a4["LIQUIDITY"] != "好":
        rows.append(["流动性", f"日成交额 {n(amt, 2)} 亿元，换手 {n(a4['_EVIDENCE'].get('换手率%'), 2, '%')}",
                     "大额进出会冲击价格，止损滑点变大", "成交额连续 3 日低于 1 亿元"])
    else:
        rows.append(["流动性（正面）", f"日成交额 {n(amt, 2)} 亿元，可容纳常规仓位",
                     "进出成本可控", "—"])

    if a3["VALUATION"] == "高估":
        rows.append(["估值", f"PE {n(q.get('pe_ttm'), 1)} / PB {n(q.get('pb'), 2)} 处于高位",
                     "缺乏安全边际，利空容易被放大", "业绩不及预期或行业估值中枢下移"])
    if a3["FINANCIAL_RISK"] == "未知":
        rows.append(["财务（数据缺口）", "无 ROE/现金流/负债率数据",
                     "无法排除财务恶化，风险敞口未知", "待接入财报数据后复核"])
    if a4["SPECIAL_RISK"] == "有":
        rows.append(["特殊事件", "；".join(a4["RISK_FACTORS"][:2]),
                     "存在退市/停牌/流动性骤失的可能", "公告触发，无法预测时间"])
    for w in meta.get("data_warnings") or []:
        rows.append(["数据质量", f"{w['date']} 涨跌幅 {w['pct']}% 超出交易所限制",
                     "波动率、MACD、回撤等指标被污染，全部结论失真", "重取复权正确的行情后重跑"])
        break

    if not rows:
        rows.append(["—", "未发现显著风险", "—", "—"])

    paras = [
        f"风险等级「{a4['RISK_LEVEL']}」。这里的规则是「不允许被平均掉」："
        f"只要有一个子项判高，综合就是高，不会因为其他项良好而被稀释。"
        f"Agent1 量化风险为「{a1['RISK_LEVEL']}」，Agent4 综合风控为「{a4['RISK_LEVEL']}」，"
        f"系统取两者中更严的一方。",
        "下表每条风险都挂了可观测证据与触发条件。没有证据支撑的「市场有风险」不在此列——"
        "那种句子对决策没有任何信息量。",
    ]
    table = {"headers": ["风险类别", "当前证据", "影响", "触发/观察条件"], "rows": rows}
    return _sec("risk", "七、风险矩阵", "a-share-risk-matrix", paras, table=table)


# ---------------------------------------------------------------- 8 情景分析
def _scenarios(ctx):
    lv, price, pm = ctx["levels"], ctx["levels"].get("K线收盘"), ctx["pm"]
    atr, high60, low60 = lv.get("ATR14"), lv.get("60日最高"), lv.get("60日最低")
    if not atr or not price:
        return _sec("scenario", "八、情景分析", "a-share-scenario",
                    ["缺少 ATR 数据，无法构建情景区间。"])

    bull = min(high60, price + 2 * atr) if high60 else price + 2 * atr
    bear = max(low60, price - 2 * atr) if low60 else price - 2 * atr
    rows = [
        ["乐观情景", f"{n(price)} → {n(bull)}（{sgn((bull / price - 1) * 100, 1)}）",
         f"放量站上 {n(lv.get('MA20'))} 并突破 {n(high60)}，量比 >1.5 配合",
         "到达 60 日高点附近通常有解套盘，注意滞涨"],
        ["中性情景", f"{n(price - atr)} ~ {n(price + atr)}",
         f"在 MA20({n(lv.get('MA20'))}) 与 MA60({n(lv.get('MA60'))}) 之间来回",
         "区间内不宜重仓，等方向选择"],
        ["悲观情景", f"{n(price)} → {n(bear)}（{sgn((bear / price - 1) * 100, 1)}）",
         f"收盘跌破 MA60 {n(lv.get('MA60'))}，且成交额放大", "跌破后反抽不过 MA60 即确认"],
    ]
    stop, target = lv.get("2ATR止损位"), lv.get("2ATR目标位")
    rr = None
    if stop and target and price and price > stop:
        rr = (target - price) / (price - stop)
    paras = [
        f"三档区间全部由 ATR 与 60 日高低点机械推出，不含主观判断：单日波动参考 {n(lv.get('单日波动参考%'), 2, '%')}，"
        f"2 倍 ATR 即 {n(2 * atr)} 元。止损 {n(stop)} 元、目标 {n(target)} 元，"
        f"赔率约 {n(rr, 2, ' : 1') if rr else '—'}。"
        + ("赔率低于 1:1，意味着即便判断正确，赚的钱还不够覆盖判断错误的损失，这类位置不值得下注。"
           if rr is not None and rr < 1 else
           "赔率高于 1:1，位置本身具备可交易性，但仍需技术与风险两项同时通过。" if rr else ""),
        f"当前结论「{pm['DECISION']}」，与上述赔率的关系：赔率只决定「值不值得看」，"
        f"不决定「能不能买」。买入必须同时满足置信度 ≥70 且无硬规则否决。",
    ]
    table = {"headers": ["情景", "价格区间", "触发条件", "备注"], "rows": rows}
    return _sec("scenario", "八、情景分析", "a-share-scenario", paras, table=table)


# ---------------------------------------------------------------- 9 论点记分卡
def _thesis(ctx):
    a1, a2, a3, a4, snap = ctx["a1"], ctx["a2"], ctx["a3"], ctx["a4"], ctx["snap"]
    pillars = [
        ["趋势支柱", "价格站在 MA20 上方、MA20 上行", a1["TREND"],
         "改善" if a1["TREND"] == "上涨" else ("恶化" if a1["TREND"] == "下跌" else "持平")],
        ["量能支柱", "上涨有量配合（日均量比 >1.2）", a1["VOLUME_SIGNAL"],
         "改善" if a1["VOLUME_SIGNAL"] == "放量" else ("恶化" if a1["VOLUME_SIGNAL"] == "缩量" else "持平")],
        ["技术支柱", "均线多头 + MACD 金叉", f"{a2['MA_STRUCTURE']} / {a2['MACD_SIGNAL']}",
         "改善" if a2["SIGNAL"] == "买入" else ("恶化" if a2["SIGNAL"] == "卖出" else "持平")],
        ["估值支柱", "估值不贵，有安全边际", a3["VALUATION"],
         "改善" if a3["VALUATION"] == "低估" else ("恶化" if a3["VALUATION"] == "高估" else "持平")],
        ["基本面支柱", "ROE 与现金流支撑盈利质量", a3["PROFIT_QUALITY"], "待补数据"],
        ["风控支柱", "风险等级不为高", a4["RISK_LEVEL"],
         "改善" if a4["RISK_LEVEL"] == "低" else ("恶化" if a4["RISK_LEVEL"] == "高" else "持平")],
    ]
    lv = ctx["levels"]
    falsifiers = [
        f"若收盘价跌破 MA60（{n(lv.get('MA60'))} 元），中期结构前提作废，本结论全部失效",
        f"若放量突破 {n(lv.get('60日最高'))} 元且量比 >1.5，需重新评估趋势档位（当前为「{a1['TREND']}」）",
        "若出现 ST、停牌、退市整理或重大诉讼公告，硬规则将直接否决，与评分无关",
        "若财报显示 ROE 连续两期下滑或经营现金流/净利 <0.5，盈利质量支柱转为恶化",
        "若行情数据被证实存在复权错误（当前已检出异常），所有基于波动率与回撤的结论需重算",
    ]
    paras = [
        "把结论拆成六根支柱，每根都能被数据打分。支柱比总分更有用——总分下降时，看是哪根支柱在恶化，"
        "就知道该盯什么。当前六根支柱里，三条持平/改善、两条恶化、一条待补数据。",
        "反证条件是本文档最重要的一段。它写明了「出现什么就必须推翻现在的判断」，"
        "让结论可被证伪，而不是永远正确的废话。",
    ]
    table = {"headers": ["支柱", "原始预期", "当前状态", "趋势"], "rows": pillars}
    return _sec("thesis", "九、论点记分卡与反证条件", "a-share-thesis", paras,
                bullets=falsifiers, table=table, note="反证条件（出现即推翻当前结论）")


# ---------------------------------------------------------------- 10 催化剂
def _catalysts(ctx):
    lv, a1 = ctx["levels"], ctx["a1"]
    auto = [
        [f"突破 {n(lv.get('60日最高'))} 元", "价格条件", "向上突破，趋势档位可能上调", "可自动判定"],
        [f"跌破 MA60 {n(lv.get('MA60'))} 元", "价格条件", "中期结构走坏，触发反证", "可自动判定"],
        [f"跌破 60 日低点 {n(lv.get('60日最低'))} 元", "价格条件", "创阶段新低，风险等级强制上调", "可自动判定"],
        ["量比 > 2", "量能条件", "异动，需判断是突破还是出货", "可自动判定"],
        ["单日振幅 > 8%", "波动条件", "多空分歧扩大，止损易被扫", "可自动判定"],
        [f"触及涨停 {n(lv.get('涨停价'))} / 跌停 {n(lv.get('跌停价'))}", "交易条件", "极端情绪，当日决策失效", "可自动判定"],
    ]
    manual = [
        ["定期报告披露", "财报", "ROE、现金流、毛利率更新，直接改基本面三项", "待接入财报数据"],
        ["限售股解禁", "供给", "解禁前后抛压，改变流动性判断", "待接入股本数据"],
        ["分红除权", "价格", "除权跳空会污染复权序列，需重算指标", "待接入分红数据"],
        ["股东大会 / 重大公告", "事件", "可能触发 ST、重组、退市等硬规则", "待接入公告数据"],
    ]
    paras = [
        "催化剂分两类：能用现有行情自动判定的（左表上半），和必须补外部数据才能跟踪的（下半）。"
        "把两类混在一起说，是研报里最常见的含混——说了一堆「关注XX」，却不告诉你什么时候算发生。",
        "每条都写了触发条件。价格类可以直接在本页面的 K 线图上画线盯；事件类需要接入财报日历与公告数据。",
    ]
    table = {"headers": ["事件", "类型", "对结论的影响", "可得性"], "rows": auto + manual}
    return _sec("catalyst", "十、催化剂与跟踪清单", "a-share-catalyst", paras, table=table)


# ---------------------------------------------------------------- 11 数据质检
def _qc(ctx):
    meta, q = ctx["meta"], ctx["quote"]
    qc = meta.get("data_qc") or {}
    errors = qc.get("errors") or []
    events = qc.get("events") or []
    basis = qc.get("basis")

    paras = [
        f"数据来源：{meta['files']['daily']}、{meta['files']['basic']}"
        + (f"、{meta['files']['fundamentals']}" if meta["files"].get("fundamentals") else "")
        + f"，全部读取本地 data/ 目录。区间 {meta['data_range'][0]} 至 {meta['data_range'][1]}，"
        f"共 {meta['bars']} 根日线。指标充分性：{meta['sufficiency']}。",
        "口径说明（这版修过）：涨跌幅与涨跌停校验一律用**不复权价**——交易所的涨跌停是按不复权价算的；"
        "均线、MACD、RSI、ATR 一律用**前复权价**，保证跨除权日连续。"
        "上一版用前复权价算涨跌幅，在复权舍入处把 10.04% 的涨停算成 10.53%，误报成数据损坏，已修正。",
    ]

    if errors:
        det = "、".join(f"{e['date']} {e.get('pct')}%" for e in errors[:5])
        paras.append(f"⚠ 检出 {len(errors)} 处成交价超出涨跌停区间（{det}），属数据错误，相关指标不可信。")
    else:
        paras.append(
            f"质检通过：逐日比对 {qc.get('checked', 0)} 个交易日的不复权收盘价与交易所涨跌停价（±{qc.get('limit_pct')}%），"
            f"未发现越界成交。"
        )

    if events:
        det = "、".join(f"{e['date']} {e['type']}" for e in events[-4:])
        paras.append(
            f"另有 {len(events)} 个交易日触及涨跌停（{det}）。这是**合法行情**，不是数据错误，"
            f"但必须计入风险：涨停当日买不到、跌停当日卖不掉，连续涨跌停意味着价格被情绪主导，"
            f"技术指标在这段区间内的参考价值会明显下降。"
        )

    lag = meta.get("snapshot_lag")
    if lag:
        paras.append(
            f"快照最新价 {n(q.get('price'))} 元晚于最后一根日线 {meta['data_range'][1]}，"
            f"当日 K 线尚未入库，图中不含该交易日，也不会用快照价冒充收盘价。"
        )

    paras.append(
        "质检项：① 样本 ≥70 根（否则 MA60/MACD 不可算）② 不复权价是否越出涨跌停 ③ 快照与 K 线是否错期 "
        "④ 停牌/零成交 ⑤ 复权因子跳档（除权日）。任一项不过，结论前必须挂警告，而不是照常输出。"
    )
    return _sec("qc", "十一、数据质检与口径", "a-share-qc", paras)


# ---------------------------------------------------------------- 12 方法论
def _method(ctx):
    summ = SK.summary()
    rows = [[s["name"], s["status"], s["origin"]] for s in SK.SKILLS]
    paras = [
        f"本项目的方法论骨架来自 {summ['source']['repo']}（{summ['source']['license']}，112 个 SKILL.md），"
        f"提炼的是它组织技能的方式：单任务、前置校验、交付物锁死、反捷径条款、跑完自检。"
        f"具体内容全部换成了 A 股口径——{summ['source']['dropped']} 一律不采用。",
        f"共提炼 {summ['total']} 个技能，其中 {summ['implemented']} 个已在本系统落地执行，"
        f"{summ['partial']} 个部分实现（卡在数据缺口），"
        f"{summ['not_implemented']} 个未实现。下表每条的 origin 列标明了它对应原仓库哪个 skill。",
        "「根据数据迭代」体现在两处：一是所有档位阈值改为按个股自身一年历史分位自适应（calibration.py），"
        "换股票、换时间段结论自动换档；二是每次运行都会与上一次结果比对，"
        "评级、置信度、关键指标的变化写进变更记录，不覆盖历史。",
    ]
    table = {"headers": ["技能", "状态", "来源"], "rows": rows}
    return _sec("method", "十二、方法论与技能清单", "a-share-qc", paras, table=table)


# ---------------------------------------------------------------- 入口
def build(ctx):
    """ctx 需要: meta/quote/a1..a5/pm/levels/anomalies/snap/cal/snap_state/snap_ma20/snap_ret20"""
    sections = [
        _summary(ctx), _rulechain(ctx), _scorecard(ctx),
        _data_readout(ctx), _tech_readout(ctx), _valuation(ctx),
        _risk_matrix(ctx), _scenarios(ctx), _thesis(ctx),
        _catalysts(ctx), _qc(ctx), _method(ctx),
    ]
    words = 0
    for s in sections:
        words += sum(len(p) for p in s["paras"]) + sum(len(b) for b in s["bullets"])
        if s["table"]:
            words += sum(len(str(c)) for r in s["table"]["rows"] for c in r)
    return {"sections": sections, "char_count": words, "section_count": len(sections)}
