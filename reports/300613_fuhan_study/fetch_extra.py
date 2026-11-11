#!/usr/bin/env python3
"""富瀚微 300613.SZ 补充数据采集 —— 补齐 ashare-data-lab 采集器未覆盖的东财序列。

覆盖: 资金流(主力/超大/大/中/小单净额与净占比)、股东户数、龙虎榜、陆股通持股、
      机构持股(季度)、高管及股东增减持、分红送转、业绩预告。

约定与 ashare-data-lab 一致:
  * 每个端点独立重试 + 失败不致命(写空并记录), 因为本地代理会间歇性 ProxyError。
  * 只对数值列 to_numeric; 文本列(营业部名/股东名)保持字符串 —— 对整表 to_numeric
    会把席位名静默变成 NaN。
  * 落盘 UTF-8-SIG CSV + 英文列名 + date 索引。
"""
from __future__ import annotations

import json
import time
from pathlib import Path

import pandas as pd
import requests

UA = {"User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7)"}
EM_HIS = "https://push2his.eastmoney.com/api/qt"
EM_DC = "https://datacenter-web.eastmoney.com/api/data/v1/get"
OUT = Path(__file__).parent / "data"

TEXT_HINT = ("name", "holder", "operate", "dept", "title", "type", "reason",
             "source", "url", "code", "date", "report", "industry", "remark")


def log(m: str) -> None:
    print(f"[extra] {m}", flush=True)


def get_json(url: str, params: dict, tries: int = 5, sleep: float = 2.0) -> dict | None:
    for i in range(tries):
        try:
            r = requests.get(url, params=params, timeout=25, headers=UA)
            if r.status_code == 200:
                return r.json()
        except Exception as exc:  # noqa: BLE001
            if i == tries - 1:
                log(f"  放弃 {url.split('?')[0].split('/')[-1]}: {type(exc).__name__}")
        time.sleep(sleep * (i + 1))
    return None


def em_dc(report: str, filt: str, *, sort: str = "TRADE_DATE", page: int = 500,
          desc: bool = True) -> pd.DataFrame | None:
    j = get_json(EM_DC, {"reportName": report, "columns": "ALL", "filter": filt,
                         "pageNumber": 1, "pageSize": page, "source": "WEB",
                         "client": "WEB", "sortColumns": sort,
                         "sortTypes": -1 if desc else 1})
    rows = ((j or {}).get("result") or {}).get("data")
    return pd.DataFrame(rows) if rows else None


def save(df: pd.DataFrame | None, name: str) -> None:
    if df is None or len(df) == 0:
        log(f"{name}: 空")
        return
    for c in df.columns:
        cl = str(c).lower()
        if any(h in cl for h in TEXT_HINT):
            continue
        if df[c].dtype == object:
            conv = pd.to_numeric(df[c], errors="coerce")
            if conv.notna().sum() >= max(1, int(0.5 * df[c].notna().sum())):
                df[c] = conv
    OUT.mkdir(parents=True, exist_ok=True)
    df.to_csv(OUT / f"{name}.csv", index=False, encoding="utf-8-sig")
    log(f"{name}: {len(df)} 行 {df.shape[1]} 列")


def idx_by_date(df: pd.DataFrame, col: str) -> pd.DataFrame:
    df[col] = pd.to_datetime(df[col])
    return df.set_index(col).sort_index()


# ─────────────── 1. 资金流(日频, 长序列) ───────────────
FF_COLS = ["date", "main_net", "small_net", "medium_net", "large_net", "super_net",
           "main_pct", "small_pct", "medium_pct", "large_pct", "super_pct",
           "close", "pct_chg"]


SINA_MF = ("https://vip.stock.finance.sina.com.cn/quotes_service/api/json_v2.php/"
           "MoneyFlow.ssl_qsfx_lscjfb")


def fetch_fund_flow_sina() -> None:
    """资金流(新浪口径) —— push2his/push2 在本机被代理整段拦截, 东财路径不可用。

    新浪口径: r0=超大单, r1=大单, r2=中单, r3=小单(成交额); *_net 为对应净额(元)。
    主力 = 超大单 + 大单(与东财 main 口径定义一致, 便于横向比较)。
    注意: 新浪的 netamount 是"全部资金净流入", 不等于主力净额 —— 两者都要留。
    """
    r = requests.get(SINA_MF, params={"page": 1, "num": 1500, "sort": "opendate",
                                      "asc": 0, "daima": "sz300613"},
                     timeout=25, headers={**UA, "Referer": "https://finance.sina.com.cn/"})
    if r.status_code != 200:
        log(f"fund_flow_sina: HTTP {r.status_code}")
        return
    rows = r.json()
    if not rows:
        log("fund_flow_sina: 空")
        return
    df = pd.DataFrame(rows)
    df["date"] = pd.to_datetime(df["opendate"])
    df = df.drop(columns=["opendate"]).set_index("date").sort_index()
    for c in df.columns:
        df[c] = pd.to_numeric(df[c], errors="coerce")
    df = df.rename(columns={"trade": "close", "changeratio": "pct_chg",
                            "turnover": "amount_wan", "netamount": "all_net_yi",
                            "ratioamount": "all_net_pct",
                            "r0": "super_amt", "r1": "large_amt",
                            "r2": "medium_amt", "r3": "small_amt",
                            "r0_net": "super_net_yi", "r1_net": "large_net_yi",
                            "r2_net": "medium_net_yi", "r3_net": "small_net_yi"})
    for c in ("all_net_yi", "super_net_yi", "large_net_yi", "medium_net_yi", "small_net_yi"):
        if c in df.columns:
            df[c] = df[c] / 1e8
    # 主力 = 超大单 + 大单
    if {"super_net_yi", "large_net_yi"} <= set(df.columns):
        df["main_net_yi"] = df["super_net_yi"] + df["large_net_yi"]
    df.index.name = "date"
    save(df.reset_index(), "fund_flow")


def fetch_fund_flow() -> None:
    """优先东财(push2his), 不可达时退回新浪 —— 本机实测东财被代理拦截。"""
    j = get_json(f"{EM_HIS}/stock/fflow/daykline/get",
                 {"lmt": 0, "klt": 101, "secid": "0.300613", "fields1": "f1,f2,f3,f7",
                  "fields2": "f51,f52,f53,f54,f55,f56,f57,f58,f59,f60,f61,f62,f63,f64,f65"},
                 tries=2)
    kl = ((j or {}).get("data") or {}).get("klines")
    if not kl:
        log("东财资金流不可达, 改用新浪")
        fetch_fund_flow_sina()
        return
    df = pd.DataFrame([k.split(",") for k in kl])
    if df.shape[1] < len(FF_COLS):
        log(f"fund_flow: 字段数 {df.shape[1]} < {len(FF_COLS)}, 跳过")
        return
    df = df.iloc[:, :len(FF_COLS)]
    df.columns = FF_COLS
    df = idx_by_date(df, "date")
    # 逐列强转数值: 上游偶发返回 "-" 占位, 直接做除法会 TypeError
    for c in df.columns:
        df[c] = pd.to_numeric(df[c], errors="coerce")
    # 单位: 净额是元, 净占比是百分数 —— 统一为"亿元"以免量级混淆
    for c in ("main_net", "small_net", "medium_net", "large_net", "super_net"):
        df[c] = df[c] / 1e8
    df = df.rename(columns={c: c.replace("_net", "_net_yi") for c in
                            ("main_net", "small_net", "medium_net", "large_net", "super_net")})
    df.index.name = "date"
    save(df.reset_index(), "fund_flow")


# ─────────────── 2. 股东户数(季度) ───────────────
def fetch_holder_num() -> None:
    df = em_dc("RPT_HOLDERNUM_DET", '(SECURITY_CODE="300613")', sort="END_DATE")
    if df is None:
        df = em_dc("RPT_HOLDERNUMLATEST", '(SECURITY_CODE="300613")', sort="END_DATE")
    if df is None:
        log("holder_num: 空")
        return
    keep = [c for c in ("SECURITY_CODE", "SECURITY_NAME_ABBR", "END_DATE", "ANN_DATE",
                        "HOLDER_NUM", "HOLDER_NUM_CHANGE", "HOLDER_NUM_RATIO",
                        "AVG_MARKET_CAP", "AVG_HOLD_NUM", "TOTAL_MARKET_CAP",
                        "HOLD_NOTICE_DATE") if c in df.columns]
    df = df[keep]
    if "END_DATE" in df.columns:
        df = idx_by_date(df, "END_DATE")
    save(df.reset_index(), "holder_num")


# ─────────────── 3. 龙虎榜 ───────────────
def fetch_dragon_tiger() -> None:
    df = em_dc("RPT_DAILYBILLBOARD_DETAILSNEW", '(SECURITY_CODE="300613")',
               sort="TRADE_DATE", page=500)
    if df is None:
        log("dragon_tiger: 空")
        return
    keep = [c for c in ("SECURITY_CODE", "SECURITY_NAME_ABBR", "TRADE_DATE", "EXPLAIN",
                        "CLOSE_PRICE", "CHANGE_RATE", "BILLBOARD_NET_AMT",
                        "BILLBOARD_BUY_AMT", "BILLBOARD_SELL_AMT",
                        "BILLBOARD_DEAL_AMT", "ACCUM_AMOUNT", "DEAL_NET_RATIO",
                        "DEAL_AMOUNT_RATIO", "TURNOVERRATE", "FREE_MARKET_CAP",
                        "EXPLANATION") if c in df.columns]
    df = df[keep]
    if "TRADE_DATE" in df.columns:
        df = idx_by_date(df, "TRADE_DATE")
    save(df.reset_index(), "dragon_tiger")


def fetch_dragon_tiger_seats() -> None:
    """龙虎榜买卖席位明细(营业部名称是文本列, 不能 to_numeric)。"""
    df = em_dc("RPT_BILLBOARD_DAILYDETAILSBUY", '(SECURITY_CODE="300613")',
               sort="TRADE_DATE", page=500)
    df2 = em_dc("RPT_BILLBOARD_DAILYDETAILSSELL", '(SECURITY_CODE="300613")',
                sort="TRADE_DATE", page=500)
    if df is not None:
        save(df, "dt_seats_buy")
    if df2 is not None:
        save(df2, "dt_seats_sell")


# ─────────────── 4. 陆股通持股 ───────────────
def fetch_north_holding() -> None:
    df = em_dc("RPT_MUTUAL_STOCK_NORTHSTA", '(SECURITY_CODE="300613")',
               sort="TRADE_DATE", page=500)
    if df is None:
        log("north_holding: 空(可能非陆股通标的)")
        return
    if "TRADE_DATE" in df.columns:
        df = idx_by_date(df, "TRADE_DATE")
    save(df.reset_index(), "north_holding")


# ─────────────── 5. 机构持股(季度) ───────────────
def fetch_inst_hold() -> None:
    df = em_dc("RPT_MAIN_ORGHOLDDETAIL", '(SECURITY_CODE="300613")',
               sort="REPORT_DATE", page=500)
    if df is None:
        log("inst_hold: 空")
        return
    if "REPORT_DATE" in df.columns:
        df = idx_by_date(df, "REPORT_DATE")
    save(df.reset_index(), "inst_hold")


# ─────────────── 6. 股东增减持 / 高管变动 ───────────────
def fetch_holder_change() -> None:
    df = em_dc("RPT_SHARE_HOLDER_INCREASE", '(SECURITY_CODE="300613")',
               sort="NOTICE_DATE", page=500)
    if df is not None:
        save(df, "holder_change")
    else:
        log("holder_change: 空")


# ─────────────── 7. 业绩预告 / 快报 ───────────────
def fetch_forecast() -> None:
    df = em_dc("RPT_PUBLIC_OP_NEWPREDICT", '(SECURITY_CODE="300613")',
               sort="REPORT_DATE", page=200)
    if df is None:
        log("forecast: 空")
        return
    if "REPORT_DATE" in df.columns:
        df = idx_by_date(df, "REPORT_DATE")
    save(df.reset_index(), "forecast")


# ─────────────── 8. 分红送转 ───────────────
def fetch_dividend() -> None:
    df = em_dc("RPT_SHAREBONUS_DET", '(SECURITY_CODE="300613")',
               sort="REPORT_DATE", page=200)
    if df is None:
        log("dividend: 空")
        return
    if "REPORT_DATE" in df.columns:
        df = idx_by_date(df, "REPORT_DATE")
    save(df.reset_index(), "dividend")


# ─────────────── 9. 限售解禁 ───────────────
def fetch_lockup() -> None:
    df = em_dc("RPT_LIFT_STAGE", '(SECURITY_CODE="300613")',
               sort="FREE_DATE", page=200)
    if df is None:
        log("lockup: 空")
        return
    save(df, "lockup")


def main() -> None:
    for fn in (fetch_fund_flow, fetch_holder_num, fetch_dragon_tiger,
               fetch_dragon_tiger_seats, fetch_north_holding, fetch_inst_hold,
               fetch_holder_change, fetch_forecast, fetch_dividend, fetch_lockup):
        log(f"--- {fn.__name__} ---")
        try:
            fn()
        except Exception as exc:  # noqa: BLE001
            log(f"  {fn.__name__} 异常: {type(exc).__name__}: {exc}")
        time.sleep(1.0)
    files = sorted(f.name for f in OUT.glob("*.csv"))
    (OUT / "_extra_manifest.json").write_text(
        json.dumps({"symbol": "300613.SZ", "files": files}, ensure_ascii=False, indent=2))
    log(f"完成, 目录共 {len(files)} 个 CSV")


if __name__ == "__main__":
    main()
