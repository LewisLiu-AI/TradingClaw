#!/usr/bin/env python3
"""指数/市场级序列采集(带新浪兜底) —— ashare-data-lab 的 fetch_index 无兜底源,
本地代理拦截东财时会整段为空, 故这里补一条新浪路径。

产出: idx_cyb / idx_hs300 / idx_zz500 / idx_cyb50 / mkt_sse(上证) / mkt_szse(深证成指) /
      mkt_csi500 / mkt_sse50。列与 ashare-data-lab 保持一致(date 索引 + OHLCV)。
"""
from __future__ import annotations

import time
from pathlib import Path

import pandas as pd
import requests

UA = {"User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7)"}
EM_KLINE = "https://push2his.eastmoney.com/api/qt/stock/kline/get"
SINA_K = ("https://money.finance.sina.com.cn/quotes_service/api/json_v2.php/"
          "CN_MarketData.getKLineData")
KCOLS = ["date", "open", "close", "high", "low", "volume", "amount",
         "amplitude", "pct_chg", "change", "turnover"]

TARGETS = {
    "idx_cyb": ("0.399006", "sz399006"),
    "idx_hs300": ("1.000300", "sh000300"),
    "idx_zz500": ("1.000905", "sh000905"),
    "idx_cyb50": ("0.399295", "sz399295"),
    "mkt_sse": ("1.000001", "sh000001"),
    "mkt_szse": ("0.399001", "sz399001"),
    "mkt_csi500": ("1.000905", "sh000905"),
    "mkt_sse50": ("1.000016", "sh000016"),
}
OUT = Path(__file__).parent / "data"


def log(m: str) -> None:
    print(f"[idx] {m}", flush=True)


def get(url: str, params: dict, tries: int = 4, sleep: float = 1.5):
    for i in range(tries):
        try:
            r = requests.get(url, params=params, timeout=25, headers=UA)
            if r.status_code == 200:
                return r
        except Exception:  # noqa: BLE001
            pass
        time.sleep(sleep * (i + 1))
    return None


def from_em(sid: str, start: str, end: str) -> pd.DataFrame | None:
    r = get(EM_KLINE, {"secid": sid, "fields1": "f1,f2,f3,f4,f5,f6",
                       "fields2": "f51,f52,f53,f54,f55,f56,f57,f58,f59,f60,f61",
                       "klt": 101, "fqt": 1, "beg": start.replace("-", ""),
                       "end": end.replace("-", ""),
                       "ut": "fa5fd1943c7b386f172d6893dbfba10b"})
    kl = ((r.json() if r else {}) or {}).get("data", {}).get("klines")
    if not kl:
        return None
    df = pd.DataFrame([dict(zip(KCOLS, k.split(","))) for k in kl])
    df["date"] = pd.to_datetime(df["date"])
    df = df.set_index("date")
    return df.apply(pd.to_numeric, errors="coerce")


def from_sina(sym: str, start: str, end: str, datalen: int = 1500) -> pd.DataFrame | None:
    r = get(SINA_K, {"symbol": sym, "scale": 240, "ma": "no", "datalen": datalen})
    if r is None:
        return None
    try:
        # 新浪返回的是非标准 JSON(键无引号), 用 pandas 容错解析
        from io import StringIO
        txt = r.text
        df = pd.read_json(StringIO(txt))
    except Exception:  # noqa: BLE001
        import json as _json
        import re
        txt = re.sub(r"(\w+):", r'"\1":', r.text)
        df = pd.DataFrame(_json.loads(txt))
    if df is None or len(df) == 0 or "day" not in df.columns:
        return None
    df["date"] = pd.to_datetime(df["day"])
    df = df.set_index("date").drop(columns=["day"])
    df = df.apply(pd.to_numeric, errors="coerce")
    df = df.rename(columns={"open": "open", "high": "high", "low": "low",
                            "close": "close", "volume": "volume"})
    return df.loc[start:end]


def main() -> None:
    start, end = "2023-01-01", "2026-09-12"
    ok, bad = [], []
    for name, (sid, ssym) in TARGETS.items():
        df = None
        try:
            df = from_em(sid, start, end)
        except Exception:  # noqa: BLE001
            df = None
        src = "东财"
        if df is None or len(df) < 100:
            df = from_sina(ssym, start, end)
            src = "新浪兜底"
        if df is None or len(df) == 0:
            log(f"{name}: 空(两源都失败)")
            bad.append(name)
            continue
        OUT.mkdir(parents=True, exist_ok=True)
        df.to_csv(OUT / f"{name}.csv", encoding="utf-8-sig")
        log(f"{name}: {len(df)} 行 {df.index.min().date()}~{df.index.max().date()} [{src}]")
        ok.append(name)
        time.sleep(0.8)
    log(f"完成 {len(ok)}/{len(TARGETS)}; 失败: {bad}")


if __name__ == "__main__":
    main()
