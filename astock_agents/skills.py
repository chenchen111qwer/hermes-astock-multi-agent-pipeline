# -*- coding: utf-8 -*-
"""从 Anthropic financial-services (Apache 2.0) 提炼的 A 股技能定义。

提炼原则
--------
原仓库 112 个 SKILL.md 是给华尔街做的（10-K、US GAAP、GICS、FactSet），内容搬不过来，
但**写法**可以搬，而且那才是它真正的价值：

  1. 一个 skill 只干一件事，名字就是工作流名（comps / dcf / earnings / morning-note）
  2. 前置校验（prerequisites）写在最前面，缺输入就不许开跑，不许拿占位数据糊弄
  3. 交付物清单锁死（"DELIVER ONLY THIS 1 FILE"），禁止自造"完成总结"之类的垃圾
  4. 反捷径条款（"DO NOT TAKE SHORTCUTS"）明确列出哪些步骤不许省略
  5. 每个 skill 带 verification checklist，跑完自检

下面 9 个 skill 是按这套骨架重写的 A 股版本，每条规则都对应本项目里真实执行的代码，
status 标明哪些已落地、哪些卡在数据缺口上——不存在"写了但没实现"的假技能。
"""

SKILLS = [
    {
        "id": "a-share-technical",
        "name": "技术结构判定",
        "origin": "equity-research/initiating-coverage (Task 1) + 自建 A 股口径",
        "purpose": "判断均线结构、动量与量价关系，输出可用于决策的结构性结论。",
        "prerequisites": ["≥70 根日线（MA60/MACD 可算）", "前复权价格序列"],
        "rules": [
            "多头结构 = MA5>MA10>MA20>MA60 且 MA20 五日斜率为正；仅两条均线交叉不算",
            "MACD 金叉/死叉用 DIF 与 DEA 的**穿越**判定，不看柱状正负（柱子变色只是动量减弱）",
            "量能分档按 5/20 日均量比在自身一年分布中的分位：≥75% 放量、≤30% 缩量",
            "RSI≥70 为超买，此时即便均线多头也只给观望，不追高",
        ],
        "outputs": ["MA_STRUCTURE", "RSI_STATUS", "MACD_SIGNAL", "SIGNAL", "_EVIDENCE"],
        "status": "已实现",
        "impl": "agents.py: tech_agent / indicators.py",
    },
    {
        "id": "a-share-regime",
        "name": "自适应分档（数据迭代）",
        "origin": "自建（原仓库为固定阈值，跨股票不可比）",
        "purpose": "把波动、动量、量能阈值换成本股自身一年历史分位，让同一套规则对不同股票自动换档。",
        "prerequisites": ["≥120 个滚动窗口样本（约 140 根日线）"],
        "rules": [
            "年化波动率分位 ≥75% 记高波动、≤25% 记低波动，25%~75% 记中",
            "近 20 日涨跌幅分位 ≥70% 记强动量、≤30% 记弱动量",
            "样本不足时退回固定阈值（45%/25%、1.2/0.8），并在输出里注明口径",
        ],
        "outputs": ["percentiles", "vol_level", "momentum", "volume_signal", "regime"],
        "status": "已实现",
        "impl": "calibration.py",
    },
    {
        "id": "a-share-valuation",
        "name": "估值档位",
        "origin": "financial-analysis/comps-analysis（A 股口径重写）",
        "purpose": "用自身历史分位 + 同申万二级板块中位数，判断估值处在什么位置。",
        "prerequisites": ["PE(TTM)/PB 快照", "≥120 个交易日的估值序列", "同板块成分股名单"],
        "rules": [
            "优先用分位：PE ≤30% 分位且 PB ≤40% 分位 → 低估；PE ≥70% 或 PB ≥80% → 高估；其余合理",
            "缺分位时退回绝对档（PE<10 且 PB<1.5 低估；PE>30 或 PB>5 高估），并在说明里注明用的是绝对档",
            "PE≤0（亏损）直接判高估，标注「无安全边际」",
            "同业对比只报「较行业中位 ±x%」，不做跨行业横向比较",
        ],
        "outputs": ["VALUATION", "_EVIDENCE.PE历史分位%", "_EVIDENCE.行业PE中位数", "_EVIDENCE.PE较行业中位%"],
        "status": "已实现",
        "impl": "agents.py: _fund_real / sources.py: valuation_history+peers",
    },
    {
        "id": "a-share-scenario",
        "name": "情景与风险收益",
        "origin": "equity-research/initiating-coverage (Task 3 valuation ranges / football field)",
        "purpose": "用 ATR 与 60 日高低点给出乐观/中性/悲观三档价格区间与触发条件。",
        "prerequisites": ["ATR14", "60 日最高/最低", "涨跌停价"],
        "rules": [
            "单日波动参考 = ATR14 / 现价，止损位取 现价 − 2×ATR，目标位取 现价 + 2×ATR",
            "悲观档锚定 60 日最低与 MA60，乐观档锚定 60 日最高与涨停价",
            "风险回报比 = (目标位−现价)/(现价−止损位)，<1 时不得给出买入结论",
        ],
        "outputs": ["scenario 三档区间", "risk_reward", "levels"],
        "status": "已实现",
        "impl": "chartdata.py: _levels / research.py: _scenarios",
    },
    {
        "id": "a-share-risk-matrix",
        "name": "风险矩阵",
        "origin": "equity-research/initiating-coverage (Task 1 risk assessment, 8–12 risks / 4 类)",
        "purpose": "把风险从'一句话提示'升级成'风险项 + 证据 + 影响 + 触发条件'的可执行表格。",
        "prerequisites": ["行情与指标", "财务数据（缺失则对应行标'待补'）"],
        "rules": [
            "四类：价格/流动性类、财务类、事件类（ST/停牌/退市）、数据质量问题",
            "每条风险必须挂可观测证据（数值或事件），不许写'市场有风险'这类空话",
            "任一类为'高'时综合风险强制为高，不允许被其余低分平均掉",
        ],
        "outputs": ["RISK_FACTORS", "risk_matrix"],
        "status": "已实现",
        "impl": "agents.py: risk_agent / research.py: _risk_matrix",
    },
    {
        "id": "a-share-thesis",
        "name": "论点记分卡",
        "origin": "equity-research/thesis-tracker",
        "purpose": "把'买入/观望'拆成若干可被数据打分的支柱，并显式写出反证条件。",
        "prerequisites": ["五 Agent 结果"],
        "rules": [
            "每根支柱 = 原始预期 / 当前状态 / 趋势（改善·持平·恶化）",
            "至少写 1 条'反证条件'：出现什么数据就必须推翻当前结论",
            "结论与支柱冲突时以支柱为准，并降低置信度",
        ],
        "outputs": ["pillars", "falsifiers"],
        "status": "已实现",
        "impl": "research.py: _thesis",
    },
    {
        "id": "a-share-catalyst",
        "name": "催化剂与跟踪清单",
        "origin": "equity-research/catalyst-calendar",
        "purpose": "列出可由现有数据自动判定的事件，以及必须补数据才能跟踪的事件。",
        "prerequisites": ["关键价位", "量能分布"],
        "rules": [
            "可自动判定：突破 60 日高、跌破 MA60、量比 >2、跌停/涨停、单日振幅 >8%",
            "需外部数据：财报披露日、解禁日、分红除权日、股东大会 —— 本地无数据时标'待接入'",
            "每条事件写清触发的价格或时间条件，不做模糊表述",
        ],
        "outputs": ["catalysts"],
        "status": "部分实现（缺日历数据）",
        "impl": "research.py: _catalysts",
    },
    {
        "id": "a-share-qc",
        "name": "数据质检",
        "origin": "自建（原仓库假设数据源可靠，A 股本地数据不可假设）",
        "purpose": "在出结论前先证明数据能用：涨跌停越界、样本充分性、快照错期、复权口径。",
        "prerequisites": ["不复权收盘价（用于涨跌停比对）", "前复权序列（用于指标）", "快照文件"],
        "rules": [
            "涨跌停一律用**不复权价**比对交易所限价：限价 = round(前收 × (1±幅度), 2)，幅度主板 10%、双创 20%、北交所 30%",
            "成交价落在限价上 → 记为「涨停/跌停事件」（合法行情，计入风险但不判数据错误）",
            "成交价越过限价 0.5% 以上 → 判数据错误，必须告警",
            "指标用前复权序列，避免除权跳空污染均线与 MACD",
            "样本 <70 根 → 明确列出算不出的指标，不许用短样本冒充一年趋势",
        ],
        "outputs": ["data_qc.errors", "data_qc.events", "sufficiency"],
        "status": "已实现",
        "impl": "chartdata.py: qc / indicators.py: sufficiency / fetch_data.py",
    },
    {
        "id": "a-share-screen",
        "name": "选股筛选",
        "origin": "equity-research/idea-generation（value/growth/quality 阈值 A 股化）",
        "purpose": "多标的横向对比与初筛，输出候选而非结论。",
        "prerequisites": ["≥2 只带日线与财务数据的标的"],
        "rules": [
            "价值：PE ≤30% 分位且 PB<1.5；成长：营收或净利同比 ≥15%；质量：ROE≥15% 且 现金流/净利≥0.8；龙头：同行业市值前 20%",
            "每只候选标出命中的规则链，不按单一指标排名代替分析",
            "输出必须带该规则的失效条件，例如低 PE 可能已反映盈利下滑",
        ],
        "outputs": ["screen.rows", "screen.tags", "screen.caveat"],
        "status": "已实现",
        "impl": "screen.py / server.py: /api/screen",
    },
]

DISTILLED_FROM = {
    "repo": "anthropics/financial-services",
    "license": "Apache License 2.0",
    "skills_total": 112,
    "kept": "skill 的组织方式（单任务 / 前置校验 / 交付物锁死 / 反捷径 / 自检清单）",
    "dropped": "美股数据口径（10-K、US GAAP、GICS）、投行交付物（CIM/Pitch Deck/LBO）、11 个美股 MCP 连接器",
}


def by_id(sid):
    for s in SKILLS:
        if s["id"] == sid:
            return s
    return None


def summary():
    done = sum(1 for s in SKILLS if s["status"] == "已实现")
    return {
        "total": len(SKILLS),
        "implemented": done,
        "partial": sum(1 for s in SKILLS if s["status"].startswith("部分")),
        "not_implemented": sum(1 for s in SKILLS if s["status"].startswith("未")),
        "source": DISTILLED_FROM,
    }
