# -*- coding: utf-8 -*-
"""从 Tushare 下载中国石油（601857.SH）最近一周的日线与每日指标，保存为 JSON。

用法：
    set TUSHARE_TOKEN=你的token
    python tushare_week.py

可选参数：
    python tushare_week.py --ts-code 601857.SH --start 20261124 --end 20261201
"""

import argparse
import json
import os
import sys
import urllib.error
import urllib.request
from datetime import date, timedelta
from pathlib import Path

API_URL = "https://api.tushare.pro"


def load_env(path):
    """把 .env 里的 KEY=VALUE 读入环境变量（已存在的环境变量优先）。"""
    if not path.is_file():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


def fetch(api_name, token, params):
    """调用 Tushare HTTP 接口，返回 [{字段: 值}, ...]。"""
    payload = {"api_name": api_name, "token": token, "params": params, "fields": ""}
    request = urllib.request.Request(
        API_URL,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
    )
    with urllib.request.urlopen(request, timeout=30) as response:
        body = json.loads(response.read().decode("utf-8"))
    if body.get("code") != 0:
        raise RuntimeError(f"[{body.get('code')}] {body.get('msg')}")
    data = body.get("data") or {}
    return [dict(zip(data.get("fields", []), row)) for row in data.get("items", [])]


def main():
    load_env(Path(__file__).resolve().parent / ".env")
    parser = argparse.ArgumentParser(description="下载中国石油最近一周的 Tushare 数据")
    parser.add_argument("--ts-code", default="601857.SH", help="股票代码，默认 601857.SH（中国石油）")
    parser.add_argument("--start", help="开始日期 YYYYMMDD，默认 7 天前")
    parser.add_argument("--end", help="结束日期 YYYYMMDD，默认今天")
    parser.add_argument("--token", default=os.getenv("TUSHARE_TOKEN"), help="Tushare token，默认读环境变量 TUSHARE_TOKEN")
    args = parser.parse_args()

    if not args.token:
        sys.exit("缺少 token：请设置环境变量 TUSHARE_TOKEN，或用 --token 传入")

    end = args.end or date.today().strftime("%Y%m%d")
    start = args.start or (date.today() - timedelta(days=7)).strftime("%Y%m%d")
    params = {"ts_code": args.ts_code, "start_date": start, "end_date": end}

    out_dir = Path(__file__).resolve().parent / "data"
    out_dir.mkdir(exist_ok=True)

    for api_name in ("daily", "daily_basic"):
        try:
            rows = fetch(api_name, args.token, params)
        except (urllib.error.URLError, RuntimeError) as exc:
            print(f"{api_name} 失败：{exc}")
            continue
        path = out_dir / f"{args.ts_code}_{api_name}_{start}_{end}.json"
        path.write_text(json.dumps(rows, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"{api_name}：{len(rows)} 条 -> {path}")


if __name__ == "__main__":
    main()
