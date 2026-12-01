# -*- coding: utf-8 -*-
"""本地 A 股投研页面服务（纯标准库，无第三方依赖）。

启动：
    python astock_agents/server.py
    python astock_agents/server.py --port 8848 --no-browser

只读 ../data/*.json，不联网。
"""
import argparse
import glob
import json
import os
import socket
import sys
import threading
import urllib.parse
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import chartdata as CD          # noqa: E402
import indicators as ind        # noqa: E402
import loader as L              # noqa: E402
import run as R                 # noqa: E402
import skills as SK             # noqa: E402

WEB_DIR = os.path.join(HERE, "web")
MIME = {".html": "text/html; charset=utf-8", ".css": "text/css; charset=utf-8",
        ".js": "application/javascript; charset=utf-8", ".json": "application/json; charset=utf-8",
        ".svg": "image/svg+xml", ".ico": "image/x-icon", ".png": "image/png"}


def list_symbols():
    """扫描 data/ 下所有有日线的标的"""
    seen = {}
    for pat in ("*_daily_adj_*.json", "*_daily_2*.json"):
        for p in glob.glob(os.path.join(L.DATA_DIR, pat)):
            base = os.path.basename(p)
            symbol = base.split("_daily_")[0]
            try:
                with open(p, "r", encoding="utf-8") as f:
                    n = len(json.load(f))
            except Exception:  # noqa: BLE001
                continue
            if symbol not in seen or n > seen[symbol]["bars"]:
                seen[symbol] = {"symbol": symbol, "bars": n}
    for s in seen.values():
        s["name"] = ""
        try:
            _, q = L.load_basic(s["symbol"])
            s["name"] = q.get("name") or ""
        except Exception:  # noqa: BLE001
            pass
    return sorted(seen.values(), key=lambda x: x["symbol"])


class Handler(BaseHTTPRequestHandler):
    server_version = "AStockResearch/1.0"

    def do_GET(self):  # noqa: N802
        u = urllib.parse.urlparse(self.path)
        path = u.path
        qs = urllib.parse.parse_qs(u.query)
        try:
            if path == "/api/stocks":
                return self._json({"ok": True, "stocks": list_symbols()})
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

    # ---------------- API
    def _analyze(self, qs):
        code = (qs.get("code") or [""])[0]
        if not code:
            return self._json({"ok": False, "error": "缺少 code 参数"}, 400)
        res = R.run(code, write_state=(qs.get("record") or ["1"])[0] != "0")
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
    ap = argparse.ArgumentParser(description="本地 A 股投研页面")
    ap.add_argument("--port", type=int, default=8848)
    ap.add_argument("--no-browser", action="store_true")
    args = ap.parse_args()

    symbols = list_symbols()
    port = _free_port(args.port)
    url = f"http://127.0.0.1:{port}/"
    if not symbols:
        print(f"[警告] {L.DATA_DIR} 里没有可用日线数据，页面会提示无标的。")
        print("       先跑：python tencent_week.py --symbol sh601857 "
              "--start 20251201 --end 20261201")
    else:
        print(f"发现 {len(symbols)} 个标的：" +
              "、".join(f"{s.get('name') or s['symbol']}({s['symbol']})" for s in symbols))
    print(f"服务已启动：{url}   （Ctrl+C 停止）")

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
