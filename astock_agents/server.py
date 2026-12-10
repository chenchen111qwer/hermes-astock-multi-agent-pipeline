# -*- coding: utf-8 -*-
"""本地 A 股投研页面服务（纯标准库，无第三方依赖）。

启动即自动迭代（默认行为）：
    1) 读 watchlist.json，联网抓最新日线 + 快照 (+ 财务/估值)，落盘 data/；
    2) 逐只跑五 Agent，把决策速览打到控制台（附带与上次运行的变化）；
    3) 起 HTTP 服务，页面轮询 /api/status，抓完自动加载最新结论。
    盘中（工作日 09:10–15:10）每 refresh_minutes 分钟再自动抓一次快照。

启动：
    python astock_agents/server.py                      # 抓数 + 起页面
    python astock_agents/server.py --no-fetch           # 离线，只读本地 data/
    python astock_agents/server.py --refresh-minutes 15 # 改盘中刷新间隔（0=只在启动时抓）
"""
import argparse
import json
import os
import socket
import sys
import threading
import time
import urllib.parse
import webbrowser
from datetime import date, datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import chartdata as CD          # noqa: E402
import indicators as ind        # noqa: E402
import loader as L              # noqa: E402
import refresh as RF            # noqa: E402
import run as R                 # noqa: E402
import skills as SK             # noqa: E402
from llm import cache as LLM_CACHE, config as LLM_CFG  # noqa: E402
from llm import prompts as LLM_PROMPTS, trace as LLM_TRACE  # noqa: E402

WEB_DIR = os.path.join(HERE, "web")
MIME = {".html": "text/html; charset=utf-8", ".css": "text/css; charset=utf-8",
        ".js": "application/javascript; charset=utf-8", ".json": "application/json; charset=utf-8",
        ".svg": "image/svg+xml", ".ico": "image/x-icon", ".png": "image/png"}

# ------------------------------------------------------------------ 刷新状态
_REFRESH_LOCK = threading.Lock()      # 同一时刻只允许一轮抓取
_STATE_LOCK = threading.Lock()
AI: dict = {"cfg": None}              # LLM 配置（启动时载入一次）


def ai_meta():
    cfg = AI.get("cfg") or LLM_CFG.load()
    d = LLM_CFG.describe(cfg)
    d["cache"] = LLM_CACHE.stats()
    d["prompt_version"] = LLM_PROMPTS.PROMPT_VERSION
    return d


STATE = {
    "running": False,
    "phase": "idle",                  # idle | fetching | ready | error
    "trigger": None,                  # startup | manual | auto
    "message": "",
    "started_at": None, "finished_at": None,
    "started_ts": 0.0, "finished_ts": 0.0,
    "progress": 0, "total": 0,
    "done": [], "failed": [],
    "with_fund": True,
    "cooldown_until": 0.0,            # 抓取失败后的冷静期，避免把数据源打封
    "last_error": None,
}


def _now():
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _patch(**kw):
    with _STATE_LOCK:
        STATE.update(kw)


def state_snapshot():
    with _STATE_LOCK:
        return json.loads(json.dumps(STATE, ensure_ascii=False))


def list_symbols():
    """扫描 data/ 下所有有日线的标的（与 loader 同一套择优规则）"""
    seen = {}
    names = os.listdir(L.DATA_DIR) if os.path.isdir(L.DATA_DIR) else []
    for base in names:
        if "_daily_" not in base or not base.endswith(".json") or "_daily_basic_" in base:
            continue
        symbol = base.split("_daily_")[0]
        try:
            path, rows, _ = L.pick_daily(symbol)
        except Exception:  # noqa: BLE001
            continue
        last = str(rows[-1].get("日期") or "")
        if symbol not in seen or (last, len(rows)) > (seen[symbol]["last_date"], seen[symbol]["bars"]):
            seen[symbol] = {"symbol": symbol, "bars": len(rows), "last_date": last,
                            "file": os.path.basename(path)}
    for s in seen.values():
        s["name"] = ""
        try:
            _, q = L.load_basic(s["symbol"])
            s["name"] = q.get("name") or ""
            s["price"] = q.get("price")
            s["pct"] = q.get("pct")
        except Exception:  # noqa: BLE001
            pass
    return sorted(seen.values(), key=lambda x: x["symbol"])


def _briefing(symbols):
    """刷新完在控制台打一份决策速览（不写迭代基线，留给页面首次加载做比对）"""
    print("\n" + "-" * 78)
    print("今日投研速览（五 Agent · 确定性规则）")
    print("-" * 78)
    for sym in symbols:
        try:
            res = R.run(sym, write_state=False, research=False)
            pm, m = res["AGENT5_PM"], res["meta"]
            it = (res.get("ITERATION") or {}).get("items") or []
            first = (res.get("ITERATION") or {}).get("first_run")
            change = "首次基线" if first else (it[0].get("change") if it else "—")
            print(f"  {m['name']}({sym})  {pm['DECISION']}  置信度 {pm['CONFIDENCE']}%  "
                  f"风险 {res['AGENT4_RISK']['RISK_LEVEL']}  "
                  f"收盘 {res['QUOTE'].get('price')}  日线至 {m['data_range'][1]}  · {change}")
        except Exception as e:  # noqa: BLE001
            print(f"  [跳过] {sym}: {type(e).__name__}: {e}")
    print("-" * 78 + "\n")


def _job(symbols, days, with_fund, trigger):
    """一轮完整的抓取任务（单线程串行，单只失败不拖垮整轮）"""
    if not _REFRESH_LOCK.acquire(blocking=False):
        return False
    try:
        _patch(running=True, phase="fetching", trigger=trigger, with_fund=with_fund,
               message="正在抓取最新数据…", started_at=_now(), finished_at=None,
               started_ts=time.time(), finished_ts=0.0,
               progress=0, total=len(symbols), done=[], failed=[])
        print(f"[刷新] {trigger} · {len(symbols)} 只 · 日线 {days} 根"
              f"{' · 含财务估值' if with_fund else ''}")
        _SUMMARY_CACHE["at"] = 0.0          # 数据要变了，新鲜度缓存作废

        def cb(i, total, r):
            with _STATE_LOCK:
                STATE["progress"] = i
                item = {"symbol": r["symbol"], "ok": r["ok"], "name": r.get("name"),
                        "last_date": r.get("last_date"), "bars": r.get("bars"),
                        "price": r.get("price"), "pct": r.get("pct"),
                        "error": r.get("error"), "seconds": r.get("seconds")}
                (STATE["done"] if r["ok"] else STATE["failed"]).append(item)
            if r["ok"]:
                print(f"  [{i}/{total}] {r.get('name')}({r['symbol']})  {r.get('bars')} 根  "
                      f"至 {r.get('last_date')}  快照 {r.get('price')}  {r.get('seconds')}s")
            else:
                print(f"  [{i}/{total}] [失败] {r['symbol']}: {r.get('error')}")

        results = RF.refresh_all(symbols, days, with_fund, on_progress=cb)
        ok = [r for r in results if r["ok"]]
        bad = [r for r in results if not r["ok"]]
        if ok:
            _patch(running=False, finished_at=_now(), finished_ts=time.time(),
                   phase="ready", last_error=None, cooldown_until=0.0,
                   message=f"成功 {len(ok)} 只，失败 {len(bad)} 只")
            print(f"[刷新] 完成：成功 {len(ok)}，失败 {len(bad)}")
            _briefing([r["symbol"] for r in ok])
        else:
            first_err = next((r.get("error") for r in bad if r.get("error")), "未知错误")
            _patch(running=False, finished_at=_now(), finished_ts=time.time(),
                   phase="error", last_error=first_err,
                   cooldown_until=time.time() + 300,
                   message=f"抓取失败：{first_err}")
            print(f"[刷新] 全部失败，5 分钟内不再自动重试：{first_err}")
            print("       页面继续用本地 data/ 里的旧数据，结论仍然可复算。")
        return True
    except Exception as e:  # noqa: BLE001
        msg = f"{type(e).__name__}: {e}"
        _patch(running=False, phase="error", message=f"刷新异常：{e}", last_error=msg,
               cooldown_until=time.time() + 300, finished_at=_now(), finished_ts=time.time())
        print(f"[刷新] 异常：{msg}")
        return False
    finally:
        _REFRESH_LOCK.release()


def start_refresh(trigger="manual", with_fund=True, symbols=None):
    cfg = RF.load_config()
    syms = symbols or cfg["symbols"] or [s["symbol"] for s in list_symbols()]
    if not syms:
        _patch(phase="error", message="watchlist.json 里没有标的")
        return False
    threading.Thread(target=_job, args=(syms, cfg["days"], with_fund, trigger),
                     daemon=True, name="refresh").start()
    return True


def start_auto_loop(minutes):
    """盘中定时刷新（只刷行情快照，财务数据变化慢不重复拉）"""
    if minutes <= 0:
        return

    def loop():
        while True:
            time.sleep(30)
            st = state_snapshot()
            if st["running"] or not RF.market_open():
                continue
            if (st.get("cooldown_until") or 0) > time.time():     # 刚失败过，先等冷静期
                continue
            last = st["finished_ts"] or st["started_ts"] or 0
            if time.time() - last < minutes * 60:
                continue
            start_refresh("auto", with_fund=False)

    threading.Thread(target=loop, daemon=True, name="auto-refresh").start()


_SUMMARY_CACHE = {"at": 0.0, "data": None}


def _summary(ttl=5.0):
    """页面每 20 秒轮询一次，数据新鲜度不用每次重解析几 MB JSON，缓存 5 秒。"""
    now = time.time()
    if _SUMMARY_CACHE["data"] is not None and now - _SUMMARY_CACHE["at"] < ttl:
        return _SUMMARY_CACHE["data"]
    cfg = RF.load_config()
    syms = cfg["symbols"] or [s["symbol"] for s in list_symbols()]
    fresh = [RF.freshness(s) for s in syms]
    bars = [f["bar_last"] for f in fresh if f["bar_last"]]
    snaps = [f["basic_date"] for f in fresh if f["basic_date"]]
    latest_bar = max(bars) if bars else None
    days_old = None
    if latest_bar:
        try:
            days_old = (date.today() - datetime.strptime(latest_bar, "%Y-%m-%d").date()).days
        except ValueError:
            days_old = None
    out = {
        "watchlist": syms,
        "refresh_minutes": cfg.get("refresh_minutes"),
        "latest_bar": latest_bar,
        "latest_snap": max(snaps) if snaps else None,
        "days_old": days_old,
        "freshness": fresh,
    }
    _SUMMARY_CACHE.update(at=now, data=out)
    return out


class Handler(BaseHTTPRequestHandler):
    server_version = "AStockResearch/1.1"

    def do_GET(self):  # noqa: N802
        u = urllib.parse.urlparse(self.path)
        path = u.path
        qs = urllib.parse.parse_qs(u.query)
        try:
            if path == "/api/stocks":
                return self._json({"ok": True, "stocks": list_symbols()})
            if path == "/api/status":
                out = {"ok": True, "state": state_snapshot(), "server_time": _now(),
                       "market_open": RF.market_open(), "ai": ai_meta()}
                out.update(_summary())
                return self._json(out)
            if path == "/api/llm":
                out = {"ok": True, "ai": ai_meta(),
                       "recent": LLM_TRACE.tail(8)}
                return self._json(out)
            if path == "/api/refresh":
                return self._refresh(qs)
            if path == "/api/skills":
                out = SK.summary()
                out["skills"] = SK.SKILLS
                out["ok"] = True
                return self._json(out)
            if path == "/api/analyze":
                return self._analyze(qs)
            if path == "/api/screen":
                import screen as SC
                p = (qs.get("preset") or ["all"])[0]
                out = SC.screen(p)
                out["ok"] = True
                return self._json(out)
            if path == "/api/chart":
                return self._chart(qs)
            return self._static(path)
        except L.DataMissing as e:
            return self._json({"ok": False, "error": str(e)}, 404)
        except Exception as e:  # noqa: BLE001
            import traceback
            traceback.print_exc()
            return self._json({"ok": False, "error": f"{type(e).__name__}: {e}"}, 500)

    def do_POST(self):  # noqa: N802
        u = urllib.parse.urlparse(self.path)
        qs = urllib.parse.parse_qs(u.query)
        try:
            if u.path == "/api/refresh":
                return self._refresh(qs)
            return self._json({"ok": False, "error": f"not found: {u.path}"}, 404)
        except Exception as e:  # noqa: BLE001
            return self._json({"ok": False, "error": f"{type(e).__name__}: {e}"}, 500)

    # ---------------- API
    def _refresh(self, qs):
        st = state_snapshot()
        if st["running"]:
            return self._json({"ok": True, "started": False, "state": st,
                               "summary": _summary(), "note": "已有抓取任务在进行"})
        cool = st.get("cooldown_until") or 0
        force = (qs.get("force") or ["0"])[0] == "1"
        if not force and cool > time.time() and st.get("phase") == "error":
            wait = int(cool - time.time())
            return self._json({"ok": True, "started": False, "state": st, "summary": _summary(),
                               "note": f"上次抓取失败（{st.get('last_error')}），{wait} 秒后自动重试；"
                                       f"要立刻重试请在地址后加 force=1"})
        fund = (qs.get("fund") or ["1"])[0] != "0"
        started = start_refresh("manual", with_fund=fund)
        time.sleep(0.15)
        return self._json({"ok": True, "started": started, "state": state_snapshot(),
                           "summary": _summary()})

    def _analyze(self, qs):
        code = (qs.get("code") or [""])[0]
        if not code:
            return self._json({"ok": False, "error": "缺少 code 参数"}, 400)
        cfg = AI.get("cfg") or LLM_CFG.load()
        want = (qs.get("ai") or ["auto"])[0].lower()
        ai_on = bool(cfg.get("available")) and want not in ("0", "false", "no")
        res = R.run(code, write_state=(qs.get("record") or ["1"])[0] != "0",
                    ai=ai_on, ai_cfg=cfg)
        res["ok"] = True
        return self._json(res)

    def _chart(self, qs):
        code = (qs.get("code") or [""])[0]
        data = L.load_all(code)
        snap = ind.snapshot(data["kline"])
        payload = CD.build(data["kline"], snap, data["quote"])
        payload["ok"] = True
        payload["symbol"] = data["symbol"]
        payload["name"] = data["quote"].get("name")
        return self._json(payload)

    # ---------------- 静态文件
    def _static(self, path):
        rel = "index.html" if path in ("/", "") else path.lstrip("/")
        rel = os.path.normpath(rel).replace("\\", "/")
        if rel.startswith(".."):
            return self._json({"ok": False, "error": "forbidden"}, 403)
        full = os.path.join(WEB_DIR, rel)
        if not os.path.isfile(full):
            return self._json({"ok": False, "error": f"not found: {rel}"}, 404)
        ext = os.path.splitext(full)[1].lower()
        with open(full, "rb") as f:
            body = f.read()
        self.send_response(200)
        self.send_header("Content-Type", MIME.get(ext, "application/octet-stream"))
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _json(self, obj, status=200):
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, fmt, *args):
        sys.stderr.write("  %s  %s\n" % (self.log_date_time_string(), fmt % args))


def _free_port(preferred):
    for port in [preferred] + list(range(preferred + 1, preferred + 20)):
        with socket.socket() as s:
            if s.connect_ex(("127.0.0.1", port)) != 0:
                return port
    return preferred


def main():
    ap = argparse.ArgumentParser(description="本地 A 股投研页面（启动即抓最新数据）")
    ap.add_argument("--port", type=int, default=8848)
    ap.add_argument("--no-browser", action="store_true")
    ap.add_argument("--no-fetch", action="store_true", help="不联网，只读本地 data/")
    ap.add_argument("--refresh-minutes", type=int, default=None,
                    help="盘中自动刷新间隔（分钟，0=只在启动时抓；默认读 watchlist.json）")
    ap.add_argument("--no-ai", action="store_true", help="关闭 LLM 解读/质疑（只用确定性规则）")
    args = ap.parse_args()

    ai_cfg = LLM_CFG.load()
    if args.no_ai:
        ai_cfg["enabled"] = False
        ai_cfg["available"] = False
    AI["cfg"] = ai_cfg

    cfg = RF.load_config()
    symbols = list_symbols()
    port = _free_port(args.port)
    url = f"http://127.0.0.1:{port}/"
    if not symbols:
        print(f"[警告] {L.DATA_DIR} 里没有可用日线数据，先跑 fetch_data.py 或让本服务抓一次。")
    else:
        print(f"发现 {len(symbols)} 个标的：" +
              "、".join(f"{s.get('name') or s['symbol']}({s['symbol']})" for s in symbols))

    print(f"服务启动：{url}   （Ctrl+C 停止）")
    if ai_cfg.get("available"):
        print(f"AI 复核：已启用（{ai_cfg.get('provider')}/{ai_cfg.get('model')}，"
              f"key 来自 {ai_cfg.get('key_source')}，prompt {LLM_PROMPTS.PROMPT_VERSION}）")
    else:
        print(f"AI 复核：未启用（{ai_cfg.get('key_source')}）—— 页面只跑确定性规则")
    if not args.no_fetch:
        watch = cfg["symbols"] or [s["symbol"] for s in symbols]
        print(f"启动抓取：{len(watch)} 只标的（{'、'.join(watch)}）—— 页面会显示实时进度")
        start_refresh("startup", with_fund=True)
        minutes = cfg.get("refresh_minutes", 30) if args.refresh_minutes is None else args.refresh_minutes
        start_auto_loop(minutes)
    else:
        print("已跳过联网抓取（--no-fetch），只读本地 data/")

    httpd = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    if not args.no_browser:
        threading.Timer(0.6, lambda: webbrowser.open(url)).start()
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\n已停止。")
        httpd.server_close()


if __name__ == "__main__":
    main()
