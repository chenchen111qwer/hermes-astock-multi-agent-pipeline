/* A股投研终端 · 前端 */
const $ = s => document.querySelector(s);
const state = { analyze: null, chart: null, hover: -1, aiOn: true, aiAvailable: false };
const MAXBARS = 120;

/* ------------------------------------------------ 工具 */
async function api(url, opts) {
  const r = await fetch(url, Object.assign({ cache: "no-store" }, opts || {}));
  let j;
  try { j = await r.json(); } catch (e) { throw new Error("服务返回非 JSON：" + r.status); }
  if (!j.ok) throw new Error(j.error || "接口失败");
  return j;
}
const num = (v, d = 2) => (v === null || v === undefined || isNaN(v)) ? "—" : Number(v).toFixed(d);
const pctTxt = v => (v === null || v === undefined) ? "—" : (v >= 0 ? "+" : "") + Number(v).toFixed(2) + "%";
const cls = v => (v === null || v === undefined) ? "flat" : (v > 0 ? "up" : v < 0 ? "down" : "flat");
const yi = v => (v === null || v === undefined) ? "—" : (Math.abs(v) >= 1e4 ? (v / 1e4).toFixed(2) + "万亿" : v.toFixed(2) + "亿");
const wan = v => (v === null || v === undefined) ? "—" : (Math.abs(v) >= 1e4 ? (v / 1e4).toFixed(2) + "亿" : Number(v).toFixed(0) + "万");
const esc = s => String(s).replace(/[&<>"]/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));

/* ------------------------------------------------ 语义配色 */
const SEM = {
  TREND: { "上涨": "pos", "下跌": "neg", "震荡": "mut", "多头": "pos", "空头": "neg" },
  MOMENTUM: { "强": "pos", "中": "mut", "弱": "neg" },
  VOLUME_SIGNAL: { "放量": "warn", "缩量": "mut", "正常": "mut" },
  VOLATILITY: { "高": "neg", "中": "warn", "低": "pos" },
  RISK_LEVEL: { "高": "neg", "中": "warn", "低": "pos" },
  MA_STRUCTURE: { "多头": "pos", "空头": "neg", "混乱": "mut" },
  RSI_STATUS: { "超买": "warn", "超卖": "warn", "中性": "mut" },
  MACD_SIGNAL: { "金叉": "pos", "死叉": "neg", "横盘": "mut" },
  SIGNAL: { "买入": "pos", "卖出": "neg", "观望": "mut" },
  VALUATION: { "低估": "pos", "合理": "mut", "高估": "neg", "未知": "mut" },
  PROFIT_QUALITY: { "优": "pos", "中": "mut", "差": "neg", "未知": "mut" },
  INDUSTRY_RANK: { "龙头": "pos", "中游": "mut", "末尾": "neg", "未知": "mut" },
  FINANCIAL_RISK: { "低": "pos", "中": "warn", "高": "neg", "未知": "mut" },
  LIQUIDITY: { "好": "pos", "中": "mut", "差": "neg" },
  SPECIAL_RISK: { "无": "pos", "有": "neg" }
};
const chip = (field, label, val) => {
  const c = (SEM[field] || {})[val] || "mut";
  return `<span class="chip ${c}">${esc(label)} · ${esc(val)}</span>`;
};

/* ------------------------------------------------ 启动 */
async function init() {
  try {
    try {
      const st = await api("/api/status");
      if (st.ai) {
        state.aiAvailable = !!st.ai.available;
        if (!st.ai.available) state.aiOn = false;
      }
    } catch (e) { state.aiOn = false; }
    const d = await api("/api/stocks");
    fillStocks(d.stocks);
    const sel = $("#stock");
    sel.onchange = () => load(sel.value);
    $("#refresh").onclick = () => load(sel.value);
    $("#fetch").onclick = triggerFetch;
    $("#aiToggle").onclick = () => {
      state.aiOn = !state.aiOn;
      $("#aiToggle").textContent = state.aiOn ? "关闭 AI" : "开启 AI";
      load($("#stock").value);
    };
    $("#aiToggle").textContent = state.aiOn ? "关闭 AI" : "开启 AI";
    if (!state.aiAvailable) { $("#aiToggle").disabled = true; $("#aiToggle").title = "未配置 LLM API key"; }
    if (!d.stocks.length) {
      showError("data/ 目录里没有可用日线数据。\n\n点右上角「抓取最新」联网抓一次，或先运行：\n  python astock_agents/fetch_data.py --symbols 601857");
      pollStatus();
      return;
    }
    await load(sel.value || d.stocks[0].symbol);
    pollStatus(400);
  } catch (e) {
    showError(e.message);
  }
}

function fillStocks(list) {
  const sel = $("#stock"), cur = sel.value;
  sel.innerHTML = list.map(s =>
    `<option value="${s.symbol}">${esc(s.name || s.symbol)}  ${s.symbol}  (${s.bars}根${s.last_date ? " · " + s.last_date.slice(5) : ""})</option>`).join("");
  if (cur && list.some(s => s.symbol === cur)) sel.value = cur;
}

/* ------------------------------------------------ 联网抓取 · 自动迭代 */
let wasRunning = false, pollTimer = null;
const fmtD = d => d && d.length === 8 ? `${d.slice(0, 4)}-${d.slice(4, 6)}-${d.slice(6)}` : (d || "");

async function triggerFetch() {
  const btn = $("#fetch");
  btn.disabled = true; btn.classList.add("busy");
  $("#status").textContent = "正在抓取…"; $("#status").className = "status";
  try {
    await api("/api/refresh", { method: "POST" });
    wasRunning = true;
    pollStatus(500);
  } catch (e) {
    showError("抓取失败：" + e.message);
    btn.disabled = false; btn.classList.remove("busy");
  }
}

async function pollStatus(delay = 1500) {
  clearTimeout(pollTimer);
  let s;
  try {
    s = await api("/api/status");
  } catch (e) {
    pollTimer = setTimeout(() => pollStatus(5000), 5000);
    return;
  }
  paintFeed(s);
  const st = s.state || {};
  const btn = $("#fetch");
  if (st.running) {
    wasRunning = true;
    btn.disabled = true; btn.classList.add("busy");
    $("#status").textContent = `抓取中 ${st.progress}/${st.total || 0}`;
    $("#status").className = "status";
    pollTimer = setTimeout(() => pollStatus(1200), delay);
  } else {
    btn.disabled = false; btn.classList.remove("busy");
    if (wasRunning) {                    // 抓完 → 自动换成最新数据重算
      wasRunning = false;
      if (st.phase === "error") {
        $("#status").textContent = "抓取失败";
        $("#status").className = "status err";
        $("#status").title = st.last_error || st.message || "";
      } else {
        await reloadStocks();
        $("#status").textContent = "已更新";
        $("#status").className = "status ok";
      }
    } else if (st.phase === "error" && $("#status").textContent === "就绪") {
      $("#status").textContent = "抓取失败";
      $("#status").className = "status err";
      $("#status").title = st.last_error || st.message || "";
    }
    pollTimer = setTimeout(() => pollStatus(20000), 20000);   // 盘中自动刷新的兜底轮询
  }
}

function paintFeed(s) {
  const el = $("#feed");
  const st = s.state || {};
  const parts = [];
  if (s.latest_bar) parts.push(s.latest_bar);
  if (st.finished_at) parts.push(`抓取 ${st.phase === "error" ? "失败 " : ""}${st.finished_at.slice(5, 16)}`);
  el.textContent = "数据 " + (parts.join(" ｜ ") || "—");
  const stale = (s.days_old === null || s.days_old === undefined) ? true : s.days_old > 4;
  el.classList.toggle("stale", stale || st.phase === "error");
  el.title = `最新快照 ${fmtD(s.latest_snap) || "—"}；` +
    (st.phase === "error" ? `抓取失败：${st.last_error || st.message}` :
      stale ? "本地数据偏旧，点「抓取最新」联网更新" : "本地数据已是最近的交易日");
}

async function reloadStocks() {
  try {
    const d = await api("/api/stocks");
    const sel = $("#stock"), cur = sel.value;
    fillStocks(d.stocks);
    const keep = d.stocks.some(x => x.symbol === cur) ? cur : (d.stocks[0] && d.stocks[0].symbol);
    if (keep) { sel.value = keep; await load(keep); }
  } catch (e) {
    showError(e.message);
  }
}

function showError(msg) {
  const el = $("#error");
  el.textContent = msg;
  el.classList.remove("hidden");
  $("#status").textContent = "出错";
  $("#status").className = "status err";
}

async function load(code) {
  const useAI = state.aiOn && state.aiAvailable;
  $("#status").textContent = useAI ? "AI 复核中…" : "加载中…";
  $("#status").className = "status";
  try {
    const [a, c] = await Promise.all([
      api(`/api/analyze?code=${encodeURIComponent(code)}&ai=${useAI ? 1 : 0}`),
      api("/api/chart?code=" + encodeURIComponent(code))
    ]);
    state.analyze = a; state.chart = c; state.hover = -1;
    $("#error").classList.add("hidden");
    renderQuote(a);
    renderDecision(a, c);
    renderAI(a);
    renderAgents(a);
    renderLevels(c.levels);
    renderAudit(a.AGENT5_PM._AUDIT);
    renderNote(a, c);
    renderWarn(a);
    renderReport(a);
    renderIteration(a);
    renderCalibration(a);
    renderSkills();
    renderScreen();
    $("#main").classList.remove("hidden");
    draw();
    $("#status").textContent = "就绪";
    $("#status").className = "status ok";
  } catch (e) {
    showError(e.message);
  }
}

/* ------------------------------------------------ 行情条 */
function renderQuote(a) {
  const q = a.QUOTE, m = a.meta;
  const basicDate = (m.files.basic.match(/_(\d{8})\.json$/) || [])[1];
  const lastBar = (m.data_range[1] || "").replace(/-/g, "");
  const lagBadge = (basicDate && lastBar && basicDate > lastBar)
    ? `<span class="badge" style="border-color:#3d3115;color:#e2b64a" title="快照日期晚于最后一根日线，当日K线尚未入本地库">快照领先1日</span>`
    : "";
  const items = [
    { html: `<div class="qs-k">标的</div><div class="qs-v qs-name">${esc(q.name)}<span class="qs-code">${q.code}</span><span class="badge">${esc(m.board)}</span>${lagBadge}</div>` },
    { k: "最新价", v: num(q.price), c: cls(q.pct) },
    { k: "涨跌幅", v: pctTxt(q.pct), c: cls(q.pct) },
    { k: "振幅", v: num(q.amplitude) + "%" },
    { k: "成交额", v: wan(q.amount_wan) },
    { k: "换手率", v: num(q.turnover) + "%" },
    { k: "量比", v: num(q.volume_ratio) },
    { k: "市盈率TTM", v: num(q.pe_ttm) },
    { k: "市净率", v: num(q.pb) },
    { k: "总市值", v: yi(q.total_cap) },
    { k: "流通市值", v: yi(q.float_cap) }
  ];
  $("#quoteStrip").innerHTML = items.map(i => i.html
    ? `<div class="qs-item">${i.html}</div>`
    : `<div class="qs-item"><div class="qs-k">${i.k}</div><div class="qs-v ${i.c || ""}">${i.v}</div></div>`).join("");

  const asof = (m.files.basic || "").replace(/^.*_daily_basic_/, "").replace(/\.json$/, "")
    .replace(/(\d{4})(\d{2})(\d{2})/, "$1-$2-$3");
  $("#asof").textContent = `快照 ${asof || "—"} ｜ 日线 ${m.data_range[0]} ~ ${m.data_range[1]}`;
}

/* ------------------------------------------------ 决策卡 */
function renderDecision(a, c) {
  const pm = a.AGENT5_PM, uv = a.USER_VIEW, lv = c.levels;
  const word = { "买入": "buy", "观望": "hold", "不买": "no" }[pm.DECISION] || "hold";
  const conf = pm.CONFIDENCE;
  const R = 30, C = 2 * Math.PI * R, off = C * (1 - conf / 100);
  const ringColor = conf >= 70 ? "var(--up)" : conf >= 60 ? "var(--warn)" : "var(--dim2)";

  $("#decisionBody").innerHTML = `
    <div class="dec-top">
      <div>
        <div class="dec-word ${word}">${esc(pm.DECISION)}</div>
        <div class="dec-head">${esc(uv["一句话"] || "")}</div>
      </div>
      <div class="ring" title="置信度">
        <svg width="74" height="74" viewBox="0 0 74 74">
          <circle cx="37" cy="37" r="${R}" fill="none" stroke="#1e242d" stroke-width="7"/>
          <circle cx="37" cy="37" r="${R}" fill="none" stroke="${ringColor}" stroke-width="7"
                  stroke-linecap="round" stroke-dasharray="${C}" stroke-dashoffset="${off}"/>
        </svg>
        <div class="rv">${conf}%</div>
      </div>
    </div>
    <ul class="reasons">${(uv.REASONS || []).map(r => `<li>${esc(r)}</li>`).join("")}</ul>
    <div class="support">
      <div class="support-h">决策支撑</div>
      <ol class="support-list">
        ${(pm.KEY_FACTORS || []).map(f => `<li>${esc(f)}</li>`).join("")}
        ${(pm._AUDIT || []).filter(l => /规则/.test(l)).map(l => `<li class="rule">${esc(l)}</li>`).join("")}
      </ol>
      <div class="support-note">${esc(pm.REASONING || "")}</div>
    </div>
    <div class="dec-risk"><b>风险提示</b> · ${esc(uv.RISK || "")}</div>
    <div class="kv-mini">
      <div><span>2ATR 止损</span><b>${num(lv["2ATR止损位"])}</b></div>
      <div><span>2ATR 目标</span><b>${num(lv["2ATR目标位"])}</b></div>
      <div><span>60日支撑</span><b>${num(lv["60日最低"])}</b></div>
      <div><span>60日压力</span><b>${num(lv["60日最高"])}</b></div>
    </div>`;
}

/* ------------------------------------------------ AI 复核卡 */
const AI_ROLE = { data: "数据面", tech: "技术面", fund: "基本面" };
const SEV = { high: "neg", medium: "warn", low: "mut", bull: "pos", bear: "neg", neutral: "mut" };

function renderAI(a) {
  const ai = a.AI, card = $("#aiCard"), el = $("#aiBody");
  if (!ai) { card.classList.add("hidden"); return; }
  card.classList.remove("hidden");

  if (!ai.enabled || !ai.available) {
    $("#aiMeta").textContent = "";
    el.innerHTML = `<div class="it-note">AI 未运行：${esc(ai.reason || ai.error || "未知原因")}（规则结论不受影响）</div>`;
    return;
  }
  const c = ai.config || {}, g = ai.guard || {}, cr = ai.critic || {}, cons = ai.constraints || {};
  $("#aiMeta").textContent =
    `prompt ${ai.prompt_version || ""} · 通过 ${g.passed || 0}/3 · ${ai.tokens || 0} tokens` +
    (ai.cache_hits ? ` · 缓存命中 ${ai.cache_hits}` : "");

  const rows = [];
  (ai.analysts || []).forEach(x => {
    rows.push(
      `<div class="ai-role">` +
      `<div class="ai-role-h"><span class="chip ${x.ok ? "pos" : "neg"}">${x.ok ? "✓" : "✗"} ${esc(AI_ROLE[x.role] || x.role)}</span>` +
      `<span class="ai-sum">${esc(x.summary || x.error || "—")}</span></div>` +
      (x.points || []).map(p =>
        `<div class="ai-point"><span class="chip ${SEV[p.stance] || "mut"}">${esc(p.stance || "note")}</span>` +
        `<span class="ai-claim">${esc(p.claim)}</span>` +
        `<span class="ai-cite">← ${esc((p.cites || []).join("、"))}</span></div>`).join("") +
      (x.watch || []).map(w => `<div class="ai-watch">◇ 反证：${esc(w)}</div>`).join("") +
      (x.dropped || []).map(d =>
        `<div class="ai-drop">✗ 丢弃 ${esc(d.where)}：无效引用 ${esc((d.cites || []).join("、") || "—")}｜` +
        `幻觉数字 ${esc((d.numbers || []).join("、") || "—")}</div>`).join("") +
      `</div>`);
  });

  if (cr.ok) {
    rows.push(`<div class="ai-role critic"><div class="ai-role-h">` +
      `<span class="chip ${cr.verdict === "dissent" ? "warn" : "pos"}">红队 ${esc(cr.verdict)}</span>` +
      `<span class="ai-sum">风险上调 ${esc(cr.escalation)} ｜ 置信度下调 ${cr.cut} ｜ 质疑 ${(cr.challenges || []).length} 条</span></div>` +
      (cr.challenges || []).map(ch =>
        `<div class="ai-point"><span class="chip ${SEV[ch.severity] || "mut"}">${esc(ch.severity || "")}</span>` +
        `<span class="ai-claim">${esc(ch.reason)}</span>` +
        `<span class="ai-cite">← ${esc((ch.cites || []).join("、"))}</span></div>`).join("") +
      `</div>`);
  } else {
    rows.push(`<div class="ai-drop">红队未完成：${esc(cr.error || "—")}（规则结论不受影响）</div>`);
  }

  rows.push(`<div class="ai-cons">` + (cons.audit || []).map(l =>
    `<div class="${/收紧/.test(l) ? "neg" : ""}">${esc(l)}</div>`).join("") + `</div>`);
  el.innerHTML = rows.join("");
}

/* ------------------------------------------------ 四个 Agent */
function evRows(ev, skip = []) {
  return Object.entries(ev || {})
    .filter(([k, v]) => !skip.includes(k) && v !== null && v !== undefined)
    .map(([k, v]) => {
      const val = Array.isArray(v) ? v.join(" / ") : String(v);
      if (val.length > 42) return `<div class="ev-row" style="display:block">
        <div class="k" style="margin-bottom:2px">${esc(k)}</div>
        <div class="v" style="max-width:100%;text-align:left;color:var(--dim)">${esc(val)}</div></div>`;
      return `<div class="ev-row"><span class="k">${esc(k)}</span><span class="v">${esc(val)}</span></div>`;
    }).join("");
}

function agentCard(title, role, chipsHtml, extraHtml) {
  return `<section class="card agent">
    <div class="card-head"><div class="ch-title">${title}<span class="a-role">${role}</span></div></div>
    <div class="chips">${chipsHtml}</div>
    ${extraHtml}
  </section>`;
}

function renderAgents(a) {
  const a1 = a.AGENT1_DATA, a2 = a.AGENT2_TECH, a3 = a.AGENT3_FUND, a4 = a.AGENT4_RISK;

  const c1 = [
    chip("TREND", "趋势", a1.TREND), chip("MOMENTUM", "动量", a1.MOMENTUM),
    chip("VOLUME_SIGNAL", "量能", a1.VOLUME_SIGNAL), chip("VOLATILITY", "波动", a1.VOLATILITY),
    chip("RISK_LEVEL", "风险", a1.RISK_LEVEL)
  ].join("");

  const c2 = [
    chip("TREND", "趋势", a2.TREND), chip("MA_STRUCTURE", "均线", a2.MA_STRUCTURE),
    chip("RSI_STATUS", "RSI", a2.RSI_STATUS), chip("MACD_SIGNAL", "MACD", a2.MACD_SIGNAL),
    chip("SIGNAL", "信号", a2.SIGNAL)
  ].join("");

  const c3 = [
    chip("VALUATION", "估值", a3.VALUATION), chip("PROFIT_QUALITY", "盈利", a3.PROFIT_QUALITY),
    chip("INDUSTRY_RANK", "行业", a3.INDUSTRY_RANK), chip("FINANCIAL_RISK", "财务", a3.FINANCIAL_RISK)
  ].join("");

  const c4 = [
    chip("RISK_LEVEL", "综合风险", a4.RISK_LEVEL), chip("LIQUIDITY", "流动性", a4.LIQUIDITY),
    chip("SPECIAL_RISK", "特殊事件", a4.SPECIAL_RISK)
  ].join("");

  const riskList = `<ul class="risklist">${(a4.RISK_FACTORS || []).map(r => `<li>${esc(r)}</li>`).join("")}</ul>`;

  $("#agents").innerHTML =
    agentCard("Agent 1", "量化数据分析", c1, `<div class="ev">${evRows(a1._EVIDENCE, ["样本"])}</div>`) +
    agentCard("Agent 2", "技术分析", c2, `<div class="ev">${evRows(a2._EVIDENCE)}</div>`) +
    agentCard("Agent 3", "基本面", c3, `<div class="ev">${evRows(a3._EVIDENCE, ["缺口"])}</div>`) +
    agentCard("Agent 4", "风险控制", c4,
      `<div class="ev">${evRows(a4._EVIDENCE)}</div>${riskList}`);
}

/* ------------------------------------------------ 价位 / 审计 / 脚注 */
function renderLevels(lv) {
  const order = ["K线收盘", "快照最新价", "MA20", "MA60", "60日最高", "60日最低", "涨停价", "跌停价",
    "ATR14", "单日波动参考%", "2ATR止损位", "2ATR目标位", "MA20-MA60偏离%", "距涨停%"];
  $("#levels").innerHTML = order.filter(k => lv[k] !== undefined && lv[k] !== null)
    .map(k => {
      const suffix = k.includes("%") ? "%" : "";
      return `<tr><td>${k}</td><td>${num(lv[k])}${suffix}</td></tr>`;
    }).join("");
}

function renderAudit(lines) {
  $("#audit").innerHTML = (lines || []).map(l => {
    const c = /规则/.test(l) ? "rule" : /\+/.test(l) && !/-/.test(l) ? "plus" : /\s-\d|\s-\d*\./.test(l) ? "minus"
      : /\+/.test(l) ? "plus" : /-/.test(l) ? "minus" : "";
    return `<li class="${c}">${esc(l)}</li>`;
  }).join("");
}

function renderWarn(a) {
  const errs = (a.meta.data_warnings) || [];
  const events = ((a.meta.data_qc || {}).events) || [];
  const el = $("#dataWarn");
  if (!errs.length && !events.length) { el.classList.add("hidden"); return; }

  const parts = [];
  if (errs.length) {
    parts.push(`<b>⚠ 数据错误</b> · 检出 ${errs.length} 处成交价越出涨跌停区间（` +
      errs.slice(0, 4).map(e => `${e.date} ${e.pct}%`).join("、") +
      `）。相关指标不可信，请先核对原始行情。`);
  }
  if (events.length) {
    const kinds = {};
    events.forEach(e => { kinds[e.type] = (kinds[e.type] || 0) + 1; });
    parts.push(`<b>涨跌停事件</b> · 区间内 ${events.length} 个交易日触及涨跌停（` +
      Object.entries(kinds).map(([k, v]) => `${k} ${v} 次`).join("、") +
      `，最近：${events.slice(-2).map(e => `${e.date.slice(5)} ${e.type}`).join("、")}）。` +
      `这是合法行情，但涨停当日无法买入、跌停当日无法卖出，已计入风险等级。`);
  }
  el.innerHTML = parts.join("<br>");
  el.classList.toggle("err", errs.length > 0);
  el.classList.remove("hidden");
}

function renderNote(a, c) {
  const m = a.meta;
  const basicDate = (m.files.basic.match(/_(\d{8})\.json$/) || [])[1] || "";
  const lag = basicDate && basicDate.replace(/(\d{4})(\d{2})(\d{2})/, "$1-$2-$3") > m.data_range[1]
    ? `；<span style="color:#e2b64a">快照日期 ${basicDate} 晚于最后一根日线 ${m.data_range[1]}，当日 K 线未入库，图中不含该日</span>` : "";
  const an = (c && c.anomalies) || [];
  const anNote = an.length
    ? `；<span style="color:#e2b64a">⚠ 数据异常：${an.length} 个交易日的单日涨跌幅超出交易所涨跌停限制（` +
      an.map(x => `${x.date} ${x.pct > 0 ? "+" : ""}${x.pct}%`).join("、") +
      `），本地数据的复权或涨跌幅口径有问题，波动率/MACD/回撤结论均受影响，请先核对原始行情再使用</span>`
    : "";
  $("#dataNote").innerHTML =
    `数据口径：<b>${esc(m.files.daily)}</b> + <b>${esc(m.files.basic)}</b>；` +
    `区间 ${m.data_range[0]} ~ ${m.data_range[1]}，${m.bars} 根日线；${esc(m.sufficiency)}${lag}${anNote}；` +
    `引擎：astock_agents（规则阈值写死在代码，同一数据必得同一结论）`;
}

/* ================================================ 图表 */
const cv = $("#chart"), cx = cv.getContext("2d");
let geo = null;

function fit() {
  const dpr = window.devicePixelRatio || 1;
  const r = cv.getBoundingClientRect();
  cv.width = Math.max(1, r.width * dpr);
  cv.height = Math.max(1, r.height * dpr);
  cx.setTransform(dpr, 0, 0, dpr, 0, 0);
  return { w: r.width, h: r.height };
}

function draw() {
  const c = state.chart;
  if (!c) return;
  const { w, h } = fit();
  cx.clearRect(0, 0, w, h);

  const n = Math.min(MAXBARS, c.dates.length);
  const s = c.dates.length - n;
  const padR = 58, padL = 8, padT = 10, padB = 20, gap = 12;
  const right = w - padR;
  const plotW = right - padL;
  const macdH = 74, volH = 56;
  const mainH = h - padT - padB - volH - macdH - gap * 2;
  if (mainH < 60 || plotW < 60) return;

  const y0 = padT, y1 = y0 + mainH;              // 主图
  const y2 = y1 + gap, y3 = y2 + volH;           // 量
  const y4 = y3 + gap, y5 = y4 + macdH;          // MACD
  const step = plotW / n;
  const bw = Math.max(1, step * 0.62);
  const X = i => padL + (i - s + 0.5) * step;

  // ---- 主图价格范围
  let lo = Infinity, hi = -Infinity;
  for (let i = s; i < c.dates.length; i++) {
    lo = Math.min(lo, c.low[i]); hi = Math.max(hi, c.high[i]);
    ["ma5", "ma10", "ma20", "ma60"].forEach(k => {
      const v = c[k][i]; if (v != null) { lo = Math.min(lo, v); hi = Math.max(hi, v); }
    });
  }
  const padP = (hi - lo) * 0.06 || 0.1;
  lo -= padP; hi += padP;
  const Y = p => y1 - (p - lo) / (hi - lo) * mainH;

  // ---- 网格 + 右侧价格轴
  cx.font = "11px ui-monospace,Menlo,monospace";
  cx.textBaseline = "middle";
  for (let g = 0; g <= 4; g++) {
    const p = lo + (hi - lo) * g / 4, y = Y(p);
    cx.strokeStyle = "rgba(255,255,255,.045)"; cx.lineWidth = 1;
    cx.beginPath(); cx.moveTo(padL, y); cx.lineTo(right, y); cx.stroke();
    cx.fillStyle = "#5a6470"; cx.textAlign = "left";
    cx.fillText(p.toFixed(2), right + 6, y);
  }

  // ---- K 线
  for (let i = s; i < c.dates.length; i++) {
    const up = c.close[i] >= c.open[i];
    const col = up ? "#f6465d" : "#2ebd85";
    const x = X(i);
    cx.strokeStyle = col; cx.fillStyle = col; cx.lineWidth = 1;
    cx.beginPath(); cx.moveTo(x, Y(c.high[i])); cx.lineTo(x, Y(c.low[i])); cx.stroke();
    const yA = Y(Math.max(c.open[i], c.close[i])), yB = Y(Math.min(c.open[i], c.close[i]));
    const hh = Math.max(1, yB - yA);
    if (up) {                                   // 阳线空心，符合 A 股习惯
      cx.fillStyle = "#0b0e11"; cx.fillRect(x - bw / 2, yA, bw, hh);
      cx.strokeStyle = col; cx.strokeRect(x - bw / 2 + .5, yA + .5, Math.max(1, bw - 1), Math.max(1, hh - 1));
    } else {
      cx.fillRect(x - bw / 2, yA, bw, hh);
    }
  }

  // ---- 均线
  const line = (arr, color, width) => {
    cx.strokeStyle = color; cx.lineWidth = width; cx.beginPath();
    let started = false;
    for (let i = s; i < arr.length; i++) {
      const v = arr[i]; if (v == null) { started = false; continue; }
      const x = X(i), y = Y(v);
      if (!started) { cx.moveTo(x, y); started = true; } else cx.lineTo(x, y);
    }
    cx.stroke();
  };
  line(c.ma5, "#ffd666", 1); line(c.ma10, "#ff9f43", 1);
  line(c.ma20, "#b37feb", 1); line(c.ma60, "#4c8dff", 1.2);

  // ---- 60日支撑/压力虚线
  const drawLevel = (p, color, label) => {
    if (!p || p < lo || p > hi) return;
    const y = Y(p);
    cx.save(); cx.setLineDash([4, 4]); cx.strokeStyle = color; cx.lineWidth = 1;
    cx.beginPath(); cx.moveTo(padL, y); cx.lineTo(right, y); cx.stroke(); cx.restore();
    cx.fillStyle = color; cx.font = "10px ui-monospace,Menlo,monospace";
    cx.textAlign = "right"; cx.textBaseline = "bottom";
    cx.fillText(label, right - 3, y - 2);
    cx.textBaseline = "middle";
  };
  drawLevel(c.levels["60日最高"], "rgba(246,70,93,.5)", "60日高 " + num(c.levels["60日最高"]));
  drawLevel(c.levels["60日最低"], "rgba(46,189,133,.5)", "60日低 " + num(c.levels["60日最低"]));

  // ---- 成交量
  let vmax = 0;
  for (let i = s; i < c.dates.length; i++) vmax = Math.max(vmax, c.volume[i]);
  for (let i = s; i < c.dates.length; i++) {
    const up = c.close[i] >= c.open[i];
    const hh = vmax ? (c.volume[i] / vmax) * (volH - 4) : 0;
    cx.fillStyle = up ? "rgba(246,70,93,.55)" : "rgba(46,189,133,.55)";
    cx.fillRect(X(i) - bw / 2, y3 - hh, bw, hh);
  }
  cx.fillStyle = "#5a6470"; cx.textAlign = "left";
  cx.fillText("VOL " + (c.volume[c.dates.length - 1] / 1e4).toFixed(1) + "万手", padL + 2, y2 + 9);

  // ---- MACD
  let mmax = 0;
  for (let i = s; i < c.dates.length; i++)
    mmax = Math.max(mmax, Math.abs(c.dif[i]), Math.abs(c.dea[i]), Math.abs(c.hist[i]));
  mmax = mmax || 1;
  const midY = y4 + macdH / 2;
  const MY = v => midY - (v / mmax) * (macdH / 2 - 3);
  cx.strokeStyle = "rgba(255,255,255,.07)"; cx.beginPath();
  cx.moveTo(padL, midY); cx.lineTo(right, midY); cx.stroke();
  for (let i = s; i < c.dates.length; i++) {
    const v = c.hist[i], x = X(i);
    cx.fillStyle = v >= 0 ? "rgba(246,70,93,.6)" : "rgba(46,189,133,.6)";
    const yv = MY(v);
    cx.fillRect(x - bw / 2, Math.min(yv, midY), bw, Math.max(1, Math.abs(yv - midY)));
  }
  const mline = (arr, color) => {
    cx.strokeStyle = color; cx.lineWidth = 1.1; cx.beginPath();
    for (let i = s; i < arr.length; i++) {
      const x = X(i), y = MY(arr[i]);
      i === s ? cx.moveTo(x, y) : cx.lineTo(x, y);
    }
    cx.stroke();
  };
  mline(c.dif, "#ffd666"); mline(c.dea, "#4c8dff");
  cx.fillStyle = "#5a6470"; cx.textAlign = "left";
  cx.fillText("MACD(12,26,9)", padL + 2, y4 + 9);

  // ---- 日期轴
  cx.textAlign = "center"; cx.fillStyle = "#5a6470";
  const ticks = 6;
  for (let t = 0; t <= ticks; t++) {
    const i = s + Math.round((n - 1) * t / ticks);
    if (i >= c.dates.length) continue;
    cx.fillText(c.dates[i].slice(2), Math.min(Math.max(X(i), padL + 14), right - 14), y5 + 10);
  }

  geo = { s, n, step, padL, right, X, Y, y0, y1, y2, y3, y4, y5, mainH, volH, macdH, lo, hi, MY, vmax };

  // ---- 悬停十字
  if (state.hover >= s && state.hover < c.dates.length) {
    const i = state.hover, x = X(i);
    cx.save();
    cx.setLineDash([3, 3]); cx.strokeStyle = "rgba(255,255,255,.35)"; cx.lineWidth = 1;
    cx.beginPath(); cx.moveTo(x, y0); cx.lineTo(x, y5); cx.stroke();
    const yc = Y(c.close[i]);
    cx.beginPath(); cx.moveTo(padL, yc); cx.lineTo(right, yc); cx.stroke();
    cx.restore();
    cx.fillStyle = "#dfe6ef"; cx.textAlign = "right";
    cx.fillText(c.close[i].toFixed(2), right + 52, yc);
  }
}

/* ---- 悬停交互 */
cv.addEventListener("mousemove", ev => {
  const c = state.chart; if (!c || !geo) return;
  const r = cv.getBoundingClientRect();
  const x = ev.clientX - r.left, y = ev.clientY - r.top;
  let idx = Math.floor((x - geo.padL) / geo.step) + geo.s;
  idx = Math.max(geo.s, Math.min(c.dates.length - 1, idx));
  if (idx !== state.hover) { state.hover = idx; draw(); }
  showTip(c, idx, x, y, r);
});
cv.addEventListener("mouseleave", () => {
  state.hover = -1; $("#tip").classList.add("hidden"); draw();
});

function showTip(c, i, x, y, rect) {
  const up = c.close[i] >= c.open[i];
  const prev = i > 0 ? c.close[i - 1] : c.open[i];
  const chg = (c.close[i] / prev - 1) * 100;
  const el = $("#tip");
  el.innerHTML = `
    <div class="t-row"><span>日期</span><b>${c.dates[i]}</b></div>
    <div class="t-row"><span>开</span><b>${num(c.open[i])}</b></div>
    <div class="t-row"><span>高</span><b>${num(c.high[i])}</b></div>
    <div class="t-row"><span>低</span><b>${num(c.low[i])}</b></div>
    <div class="t-row"><span>收</span><b class="${up ? "up" : "down"}">${num(c.close[i])}</b></div>
    <div class="t-row"><span>涨跌</span><b class="${cls(chg)}">${pctTxt(chg)}</b></div>
    <div class="t-row"><span>量</span><b>${(c.volume[i] / 1e4).toFixed(1)}万手</b></div>
    <div class="t-row"><span>MA20</span><b>${c.ma20[i] == null ? "—" : num(c.ma20[i])}</b></div>`;
  el.classList.remove("hidden");
  const tw = el.offsetWidth, th = el.offsetHeight;
  el.style.left = Math.min(x + 14, rect.width - tw - 6) + "px";
  el.style.top = Math.max(4, Math.min(y - th / 2, rect.height - th - 4)) + "px";
}

/* ---- 尺寸变化重绘 */
let rt = null;
window.addEventListener("resize", () => {
  clearTimeout(rt);
  rt = setTimeout(draw, 120);
});

/* ================================================ 研报正文 */
/* 轻量 markdown：只把 **粗体** 转成 <strong>，其余一律转义 */
const md = s => esc(s).replace(/\*\*(.+?)\*\*/g, "<strong>$1</strong>");

function renderReport(a) {
  const r = a.RESEARCH;
  if (!r) return;
  $("#reportMeta").textContent = `${r.section_count} 节 · 约 ${r.char_count} 字 · 每句挂数据`;
  $("#toc").innerHTML = r.sections.map(s =>
    `<a href="#sec-${s.id}">${esc(s.title)}</a>`).join("");

  $("#report").innerHTML = r.sections.map(s => {
    const paras = (s.paras || []).map(p => `<p>${md(p)}</p>`).join("");
    const bullets = (s.bullets || []).length
      ? `<ul class="rb">${s.bullets.map(b => `<li>${md(b)}</li>`).join("")}</ul>` : "";
    const table = s.table
      ? `<table class="rt"><thead><tr>${s.table.headers.map(h => `<th>${esc(h)}</th>`).join("")}</tr></thead>
         <tbody>${s.table.rows.map(row => `<tr>${row.map(c => `<td>${md(c)}</td>`).join("")}</tr>`).join("")}</tbody></table>`
      : "";
    const note = s.note ? `<div class="rnote">${esc(s.note)}</div>` : "";
    return `<article class="rsec" id="sec-${s.id}">
      <h3>${esc(s.title)}<span class="rskill">${esc(s.skill)}</span></h3>
      <div class="rbody">${paras}${note}${bullets}${table}</div>
    </article>`;
  }).join("");
}

/* ================================================ 迭代记录 */
function renderIteration(a) {
  const it = a.ITERATION || { items: [] };
  const head = it.first_run
    ? "首次运行 · 已建立基线"
    : `上次 ${esc(it.prev_at || "—")} → 本次 ${esc(it.ran_at || "—")}`;
  $("#iteration").innerHTML = `
    <div class="it-head">${head}</div>
    <table class="it"><thead><tr><th>项目</th><th>上次</th><th>本次</th><th>变化</th></tr></thead>
      <tbody>${(it.items || []).map(x => `<tr>
        <td>${esc(x.name)}</td><td class="dim">${esc(x.from)}</td>
        <td><b>${esc(x.to)}</b></td><td>${esc(x.change)}</td></tr>`).join("")}</tbody></table>
    <div class="it-note">每次点「重算」都会与上次结果比对，基线存在 <code>astock_agents/state/</code>，不覆盖历史。</div>`;
}

/* ================================================ 自适应分档 */
function renderCalibration(a) {
  const c = a.CALIBRATION;
  if (!c) return;
  const p = c.percentiles || {}, cur = c.current || {};
  const rows = [
    { label: "年化波动率", val: num(cur.vol, 1) + "%", pct: p.vol, level: c.vol_level, basis: c.vol_basis, sem: "VOLATILITY" },
    { label: "近20日涨跌", val: (cur.ret20 >= 0 ? "+" : "") + num(cur.ret20) + "%", pct: p.ret20, level: c.momentum, basis: c.momentum_basis, sem: "MOMENTUM" },
    { label: "5/20日均量比", val: num(cur.vol_ratio), pct: p.vol_ratio, level: c.volume_signal, basis: c.volume_basis, sem: "VOLUME_SIGNAL" },
    { label: "60日回撤", val: num(cur.dd60, 1) + "%", pct: p.dd60, basis: "回撤越深分位越低，与该股常态对比" },
    { label: "RSI14", val: num(cur.rsi, 1), pct: p.rsi, basis: "分位 >85 才算该股自身意义上的超买" }
  ];
  $("#calibration").innerHTML = rows.map(r => {
    const pct = (r.pct === null || r.pct === undefined) ? null : r.pct;
    return `<div class="calrow">
      <div class="cal-top">
        <span class="cal-l">${esc(r.label)}</span>
        <span class="cal-v">${esc(r.val)}</span>
        <span class="cal-p">${pct === null ? "样本不足" : "分位 " + pct + "%"}</span>
        ${r.level ? `<span class="chip ${(SEM[r.sem] || {})[r.level] || "mut"}">${esc(r.level)}</span>` : ""}
      </div>
      <div class="cal-bar"><div class="cal-mark" style="left:${pct === null ? 0 : pct}%"></div></div>
      <div class="cal-basis">${esc(r.basis || "")}</div>
    </div>`;
  }).join("") + `<div class="it-note">${esc(c.note || "")}；样本 ${c.samples} 个滚动窗口。</div>`;
}

/* ================================================ 技能清单 */
let skillCache = null;
async function renderSkills() {
  try {
    if (!skillCache) skillCache = await api("/api/skills");
    const s = skillCache;
    $("#skillMeta").textContent =
      `提炼自 ${s.source.repo}（${s.source.license}）· ${s.source.skills_total} 个 SKILL.md → ${s.total} 个 A 股技能`;
    $("#skills").innerHTML = `
      <table class="sk"><thead><tr><th>技能</th><th>状态</th><th>来源（原仓库对应 skill）</th><th>职责</th></tr></thead>
      <tbody>${s.skills.map(x => `<tr>
        <td><b>${esc(x.name)}</b><div class="sk-id">${esc(x.id)}</div></td>
        <td><span class="chip ${x.status === "已实现" ? "pos" : x.status.startsWith("部分") ? "warn" : "mut"}">${esc(x.status)}</span></td>
        <td class="sk-src">${esc(x.origin)}</td>
        <td>${esc(x.purpose)}</td></tr>`).join("")}</tbody></table>
      <div class="sk-note"><b>保留</b>：${esc(s.source.kept)}<br><b>未采用</b>：${esc(s.source.dropped)}</div>`;
  } catch (e) {
    $("#skills").innerHTML = `<div class="it-note">技能清单加载失败：${esc(e.message)}</div>`;
  }
}

/* ================================================ 选股筛选 */
const screenCache = {};
async function renderScreen(preset) {
  preset = preset || "all";
  const el = $("#screen");
  el.innerHTML = `<div class="it-note">计算中…（8 只标的逐只跑五 Agent，约 1–3 秒）</div>`;
  try {
    if (!screenCache[preset]) screenCache[preset] = await api("/api/screen?preset=" + preset);
    const d = screenCache[preset];
    const p = d.presets.find(x => x.key === preset) || d.presets[0];
    $("#screenMeta").textContent = `${d.total} 只 · ${p.desc}`;
    $("#screenPresets").innerHTML = d.presets.map(x =>
      `<button class="ghost ${x.key === preset ? "on" : ""}" data-preset="${x.key}">${x.name}</button>`).join("");

    const decCls = v => v === "买入" ? "up" : v === "不买" ? "down" : "flat";
    const tagTxt = { value: "价值", growth: "成长", quality: "质量", leader: "龙头" };
    el.innerHTML = `
      <table class="sc">
        <thead><tr>
          <th>标的</th><th>行业</th><th>决策</th><th>置信</th><th>风险</th>
          <th>走势 / 均线</th><th>PE</th><th>PE分位</th><th>PB</th><th>ROE</th>
          <th>净利同比</th><th>现金流/净利</th><th>标签</th><th>市值</th>
        </tr></thead>
        <tbody>${d.rows.map(r => `<tr data-sym="${r.symbol}" title="点击载入该标的">
          <td><b>${esc(r.name)}</b><span class="sc-code">${r.symbol}</span>
              ${r.qc_events ? `<span class="dot" title="有 ${r.qc_events} 个涨跌停交易日"></span>` : ""}
              ${r.qc_errors ? `<span class="dot err" title="数据质检未通过"></span>` : ""}</td>
          <td class="dim">${esc(r.industry || "—")}</td>
          <td class="${decCls(r.decision)}">${esc(r.decision)}</td>
          <td><b>${r.confidence}%</b></td>
          <td class="${r.risk === "高" ? "down" : r.risk === "中" ? "" : "up"}">${esc(r.risk)}</td>
          <td class="dim">${esc(r.trend)} / ${esc(r.ma)}</td>
          <td>${num(r.pe, 1)}</td>
          <td>${r.pe_pct === null ? "—" : r.pe_pct + "%"}</td>
          <td>${num(r.pb, 2)}</td>
          <td>${r.roe == null ? "—" : num(r.roe, 1) + "%"}</td>
          <td class="${(r.np_yoy || 0) >= 0 ? "up" : "down"}">${r.np_yoy == null ? "—" : (r.np_yoy > 0 ? "+" : "") + num(r.np_yoy, 1) + "%"}</td>
          <td>${num(r.ocf_np, 2)}</td>
          <td>${(r.tags || []).map(t => `<span class="chip mut">${tagTxt[t] || t}</span>`).join("") || "—"}</td>
          <td class="dim">${r.cap ? (r.cap >= 1e4 ? (r.cap / 1e4).toFixed(2) + "万亿" : r.cap.toFixed(0) + "亿") : "—"}</td>
        </tr>`).join("")}</tbody>
      </table>
      <div class="it-note"><b>规则失效条件</b>：${esc(d.caveat)}
        ${(d.errors || []).length ? `；抓取失败：${d.errors.map(e => esc(e.symbol)).join("、")}` : ""}
        <br>筛选只产生候选，不产生结论；每只候选仍需过五 Agent 硬规则才能给决策。</div>`;
  } catch (e) {
    el.innerHTML = `<div class="it-note">筛选失败：${esc(e.message)}</div>`;
  }
}

/* 展开 / 收起 + 筛选交互 */
document.addEventListener("click", ev => {
  if (ev.target.id === "expandAll") $("#report").classList.remove("collapsed");
  if (ev.target.id === "collapseAll") $("#report").classList.add("collapsed");
  const btn = ev.target.closest("[data-preset]");
  if (btn) { renderScreen(btn.dataset.preset); return; }
  const row = ev.target.closest("tr[data-sym]");
  if (row && row.dataset.sym) {
    const sel = $("#stock");
    sel.value = row.dataset.sym;
    load(row.dataset.sym);
    window.scrollTo({ top: 0, behavior: "smooth" });
  }
});

init();
