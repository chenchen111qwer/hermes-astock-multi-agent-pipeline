# -*- coding: utf-8 -*-
"""免费下载股票行情：腾讯行情 + 东方财富公开接口，无需 token / 积分。

默认下载中国石油（sh601857）最近一周的：
1. 日线：开高低收、成交量、涨跌幅（前复权）—— 腾讯
2. 每日基础指标（最新快照）：换手率、量比、PE、PB、总市值、流通市值 —— 腾讯
3. 财务/估值/同业：最新报告期盈利指标、PE/PB 分位、同板块市值前 5 公司 —— 东财

用法：
    python tencent_week.py
    python tencent_week.py --start 20261124 --end 20261201
"""

import argparse
import json
import urllib.parse
import urllib.request
from datetime import date, datetime, timedelta
from pathlib import Path

KLINE_URL = (
    "https://web.ifzq.gtimg.cn/appstock/app/fqkline/get"
    "?param={symbol},day,{beg},{end},320,qfq"
)
QUOTE_URL = "https://qt.gtimg.cn/q={symbol}"
EM_URL = "https://datacenter-web.eastmoney.com/api/data/v1/get"


def get_bytes(url):
    request = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(request, timeout=20) as response:
        return response.read()


def download_daily(symbol, start, end):
    """start/end 为 YYYYMMDD；多取 10 天用于计算首日涨跌幅。"""
    beg = (datetime.strptime(start, "%Y%m%d") - timedelta(days=10)).strftime("%Y-%m-%d")
    url = KLINE_URL.format(symbol=symbol, beg=beg, end=datetime.strptime(end, "%Y%m%d").strftime("%Y-%m-%d"))
    data = json.loads(get_bytes(url).decode("utf-8"))["data"][symbol]
    klines = data.get("qfqday") or data.get("day") or []

    rows = []
    prev_close = None
    for item in klines:
        day, open_, close, high, low, volume = item[:6]
        pct = round((float(close) - prev_close) / prev_close * 100, 2) if prev_close else None
        rows.append({
            "日期": day,
            "开盘": float(open_),
            "收盘": float(close),
            "最高": float(high),
            "最低": float(low),
            "成交量(手)": float(volume),
            "涨跌幅(%)": pct,
        })
        prev_close = float(close)

    start_fmt = datetime.strptime(start, "%Y%m%d").strftime("%Y-%m-%d")
    return [row for row in rows if row["日期"] >= start_fmt]


def download_basic(symbol):
    """最新交易日的指标快照（腾讯行情字段以 ~ 分隔）。"""
    text = get_bytes(QUOTE_URL.format(symbol=symbol)).decode("gbk", "ignore")
    f = text.split('"')[1].split("~")
    return {
        "名称": f[1],
        "代码": f[2],
        "最新价": float(f[3]),
        "昨收": float(f[4]),
        "涨跌幅(%)": float(f[32]),
        "成交量(手)": float(f[6]),
        "成交额(万元)": float(f[37]),
        "换手率(%)": float(f[38]),
        "市盈率(TTM)": float(f[39]),
        "振幅(%)": float(f[43]),
        "流通市值(亿元)": float(f[44]),
        "总市值(亿元)": float(f[45]),
        "市净率": float(f[46]),
        "量比": float(f[49]),
    }


def em_query(report_name, columns="ALL", flt="", sort_columns="", sort_types="-1",
             page_size=50, source="WEB"):
    """东财数据中心通用查询，返回 result.data 列表。"""
    params = {
        "reportName": report_name,
        "columns": columns,
        "filter": flt,
        "pageSize": str(page_size),
        "pageNumber": "1",
        "source": source,
        "client": "PC" if source == "HSF10" else "WEB",
    }
    if sort_columns:
        params["sortColumns"] = sort_columns
        params["sortTypes"] = sort_types
    url = EM_URL + "?" + urllib.parse.urlencode(params)
    result = json.loads(get_bytes(url).decode("utf-8", "ignore")).get("result") or {}
    return result.get("data") or []


def secucode(symbol):
    """sh601857 -> 601857.SH"""
    return f"{symbol[2:]}.{symbol[:2].upper()}"


def percentile(values, current):
    """当前值在历史序列中的分位（低于等于它的样本占比，%）。"""
    nums = sorted(v for v in values if v and v > 0)
    if not nums or not current or current <= 0:
        return None
    return round(sum(1 for v in nums if v <= current) / len(nums) * 100, 1)


def download_fundamentals(symbol):
    """财务指标（东财 F10）+ 估值分位 + 同板块前 5 大公司。"""
    code = symbol[2:]
    fin = em_query(
        "RPT_F10_FINANCE_MAINFINADATA",
        flt=f'(SECUCODE="{secucode(symbol)}")',
        sort_columns="REPORT_DATE",
        page_size=1,
        source="HSF10",
    )[0]

    hist = em_query(
        "RPT_VALUEANALYSIS_DET",
        columns="TRADE_DATE,BOARD_CODE,BOARD_NAME,TOTAL_MARKET_CAP,PE_TTM,PB_MRQ",
        flt=f'(SECURITY_CODE="{code}")',
        sort_columns="TRADE_DATE",
        page_size=5000,
    )
    latest = hist[0]
    pe, pb = latest["PE_TTM"], latest["PB_MRQ"]

    peers = em_query(
        "RPT_VALUEANALYSIS_DET",
        columns="SECURITY_CODE,SECURITY_NAME_ABBR,TOTAL_MARKET_CAP,PE_TTM,PB_MRQ",
        flt=f'(BOARD_CODE="{latest["BOARD_CODE"]}")(TRADE_DATE=\'{latest["TRADE_DATE"][:10]}\')',
        sort_columns="TOTAL_MARKET_CAP",
        page_size=10,
    )

    def num(value, digits=2):
        return None if value is None else round(float(value), digits)

    return {
        "symbol": symbol,
        "board_name": latest["BOARD_NAME"],
        "latest": {
            "报告期": fin["REPORT_DATE_NAME"],
            "ROE加权%": num(fin["ROEJQ"]),
            "毛利率%": num(fin["XSMLL"]),
            "净利率%": num(fin["XSJLL"]),
            "营收同比%": num(fin["TOTALOPERATEREVETZ"]),
            "净利同比%": num(fin["PARENTNETPROFITTZ"]),
            "经营现金流/净利润": num(fin["NCO_NETPROFIT"]),
            "资产负债率%": num(fin["ZCFZL"]),
            "流动比率": num(fin["LD"]),
        },
        "valuation": {
            "pe_ttm": num(pe),
            "pb_mrq": num(pb),
            "pe_pct": percentile([row["PE_TTM"] for row in hist], pe),
            "pb_pct": percentile([row["PB_MRQ"] for row in hist], pb),
        },
        "peers": [
            {
                "code": row["SECURITY_CODE"],
                "name": row["SECURITY_NAME_ABBR"],
                "cap": int(row["TOTAL_MARKET_CAP"]),
                "pe": num(row["PE_TTM"]),
                "pb": num(row["PB_MRQ"]),
            }
            for row in peers
            if row["SECURITY_CODE"] != code
        ][:5],
    }


def main():
    parser = argparse.ArgumentParser(description="免费下载个股最近一周行情与基本面（腾讯 + 东财接口）")
    parser.add_argument("--symbol", default="sh601857", help="腾讯代码，默认 sh601857（中国石油）")
    parser.add_argument("--start", help="开始日期 YYYYMMDD，默认 7 天前")
    parser.add_argument("--end", help="结束日期 YYYYMMDD，默认今天")
    args = parser.parse_args()

    end = args.end or date.today().strftime("%Y%m%d")
    start = args.start or (date.today() - timedelta(days=7)).strftime("%Y%m%d")

    out_dir = Path(__file__).resolve().parent / "data"
    out_dir.mkdir(exist_ok=True)

    daily = download_daily(args.symbol, start, end)
    daily_path = out_dir / f"{args.symbol}_daily_{start}_{end}.json"
    daily_path.write_text(json.dumps(daily, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"日线：{len(daily)} 条 -> {daily_path}")

    basic = download_basic(args.symbol)
    basic_path = out_dir / f"{args.symbol}_daily_basic_{end}.json"
    basic_path.write_text(json.dumps(basic, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"基础指标 -> {basic_path}")

    fundamentals = download_fundamentals(args.symbol)
    fundamentals_path = out_dir / f"{args.symbol}_fundamentals.json"
    fundamentals_path.write_text(
        json.dumps(fundamentals, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(f"财务/估值/同业 -> {fundamentals_path}")


if __name__ == "__main__":
    main()
