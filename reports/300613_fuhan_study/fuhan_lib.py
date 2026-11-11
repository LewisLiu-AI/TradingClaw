#!/usr/bin/env python3
"""富瀚微 300613.SZ 研究的数据汇聚与特征层。

与 301526 研究的 swing_lib 同构, 但列名映射按本目录实际落盘口径重写:
  margin.csv         → rz_balance / rz_buy / rz_net / rz_balance_pct_float / rzrq_balance
                       (两融, 交易所**晚间**披露 ⇒ 统一 shift(1))
  fund_flow.csv      → main_net_yi(超大+大单净额, 亿元) / all_net_yi / 各档净额
                       (新浪口径; 东财 push2his 在本机被代理整段拦截)
  block_trade.csv    → amount(元) + premium_pct(折溢价%, 负=折价派发)
  lhb.csv            → BILLBOARD_NET_AMT(龙虎榜净买额)
  holders.csv        → HOLDER_NUM(股东户数, 季度披露 ⇒ +45 天滞后)
  mkt_margin.csv     → mkt_rz_balance_sh(沪市单边, 完整; 两市合计有 201 天缺口)

因果约定: 所有特征只用 T 日收盘及之前已知的信息; 决策在 T 日收盘生成, T+1 开盘成交。
"""
from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd

DATA = Path(__file__).parent / "data"
WS_START = "2025-01-01"   # 用户要求的分析窗口起点
WS_END = "2026-09-11"


def _read(name: str, *, sub: str = "") -> pd.DataFrame | None:
    p = DATA / (f"{sub}/" if sub else "") / f"{name}.csv"
    if not p.exists():
        return None
    df = pd.read_csv(p)
    if "date" in df.columns:
        df["date"] = pd.to_datetime(df["date"])
        df = df.set_index("date").sort_index()
    return df[~df.index.duplicated(keep="last")]


def load_panel() -> pd.DataFrame:
    """前复权行情为主表, 左连接全部辅助源。"""
    px = _read("px_qfq")
    raw = _read("px_raw")
    px["close_raw"] = raw["close"]
    px["adj_factor"] = px["close"] / px["close_raw"]

    for nm, tag in (("idx_cyb", "cyb"), ("idx_hs300", "hs300"),
                    ("idx_zz500", "zz500"), ("idx_cyb50", "cyb50")):
        d = _read(nm)
        if d is not None:
            px[f"idx_{tag}"] = d["close"]

    mg = _read("margin")
    if mg is not None:
        for c in ("rz_balance", "rz_buy", "rz_net", "rz_balance_pct_float",
                  "rq_balance", "rzrq_balance", "float_mktcap"):
            if c in mg.columns:
                px[c] = mg[c]

    mkt_mg = _read("mkt_margin")
    if mkt_mg is not None:
        # 用沪市单边(完整), 两市合计在 2024-06~2025-06 缺 201 天
        px["mkt_rz_balance_sh"] = mkt_mg["mkt_rz_balance_sh"]

    ff = _read("fund_flow")
    if ff is not None:
        for c in ("main_net_yi", "all_net_yi", "super_net_yi", "large_net_yi",
                  "medium_net_yi", "small_net_yi", "all_net_pct"):
            if c in ff.columns:
                px[c] = ff[c]

    bt = _read("block_trade")
    if bt is not None:
        amt = bt.groupby(level=0)["amount"].sum()
        prem = bt.groupby(level=0).apply(
            lambda g: np.average(g["premium_pct"], weights=g["amount"])
            if g["amount"].sum() > 0 else np.nan, include_groups=False)
        px["block_amount"] = amt.reindex(px.index).fillna(0.0)
        px["block_premium"] = prem.reindex(px.index)

    lhb = _read("lhb")
    if lhb is not None and "BILLBOARD_NET_AMT" in lhb.columns:
        px["lhb_net"] = lhb["BILLBOARD_NET_AMT"].groupby(level=0).sum()\
            .reindex(px.index).fillna(0.0)

    hd = _read("holders")
    if hd is not None and "HOLDER_NUM" in hd.columns:
        s = pd.to_numeric(hd["HOLDER_NUM"], errors="coerce").dropna()
        s.index = s.index + pd.Timedelta(days=45)     # 季度披露滞后
        px["holder_num"] = s.reindex(px.index.union(s.index)).ffill().reindex(px.index)
        px["holder_num_chg"] = px["holder_num"].pct_change(60) * 100

    return px.loc[:, ~px.columns.duplicated()]


# ──────────────────────────── 特征 ────────────────────────────

def _rsi(s: pd.Series, n: int) -> pd.Series:
    d = s.diff()
    up = d.clip(lower=0).ewm(alpha=1 / n, adjust=False).mean()
    dn = (-d.clip(upper=0)).ewm(alpha=1 / n, adjust=False).mean()
    return (100 - 100 / (1 + up / dn.replace(0, np.nan))).fillna(50.0)


LAGGED = ("rz_balance", "rz_buy", "rz_net", "rz_balance_pct_float", "rq_balance",
          "rzrq_balance", "main_net_yi", "all_net_yi", "super_net_yi", "large_net_yi",
          "medium_net_yi", "small_net_yi", "all_net_pct", "lhb_net")


def add_features(d: pd.DataFrame, *, strict_lag: bool = True) -> pd.DataFrame:
    """因果特征。strict_lag=True 时把"晚间披露"类数据统一 shift(1)(偏保守)。"""
    d = d.copy()
    d.index = pd.to_datetime(d.index)
    d = d[~d.index.duplicated(keep="last")].sort_index()
    c, h, l, v = d["close"], d["high"], d["low"], d["volume"]

    for n in (3, 5, 10, 20, 60, 120):
        d[f"ret{n}"] = c.pct_change(n) * 100
    for n in (5, 10, 20, 60, 120):
        d[f"ma{n}"] = c.rolling(n).mean()
    d["dist_ma20"] = (c / d["ma20"] - 1) * 100
    d["dist_ma60"] = (c / d["ma60"] - 1) * 100
    d["ma20_slope"] = (d["ma20"] - d["ma20"].shift(10)) / d["ma20"].shift(10).abs() * 100
    d["ma60_slope"] = (d["ma60"] - d["ma60"].shift(20)) / d["ma60"].shift(20).abs() * 100
    d["rsi14"] = _rsi(c, 14)
    tr = pd.concat([h - l, (h - c.shift()).abs(), (l - c.shift()).abs()], axis=1).max(axis=1)
    d["atr_pct"] = tr.ewm(alpha=1 / 14, adjust=False).mean() / c * 100
    d["dd_high20"] = (c / h.rolling(20).max() - 1) * 100
    d["dd_high60"] = (c / h.rolling(60).max() - 1) * 100
    d["up_low20"] = (c / l.rolling(20).min() - 1) * 100
    d["new_high20"] = (c > c.rolling(20).max().shift(1)).astype(int)
    d["new_high60"] = (c > c.rolling(60).max().shift(1)).astype(int)
    d["vol_ratio"] = v / v.rolling(20).mean()
    if "turnover" in d.columns:
        d["turnover_ma5"] = d["turnover"].rolling(5).mean()
    d["amplitude"] = (h - l) / c.shift() * 100
    if "pct_chg" not in d.columns:
        d["pct_chg"] = c.pct_change() * 100          # 行情源未给涨跌幅时自算
    d["limit_up"] = (d["pct_chg"] > 19.0).astype(int)

    # 大盘
    if "idx_cyb" in d.columns:
        d["mkt_ret5"] = d["idx_cyb"].pct_change(5) * 100
        d["mkt_ret20"] = d["idx_cyb"].pct_change(20) * 100
        d["mkt_dd60"] = (d["idx_cyb"] / d["idx_cyb"].rolling(60).max() - 1) * 100
        d["rel_str20"] = d["ret20"] - d["mkt_ret20"]

    # 晚间披露类 → shift(1)
    src = d
    if strict_lag:
        src = d.copy()
        for cname in LAGGED:
            if cname in d.columns:
                src[cname] = d[cname].shift(1)

    if "rz_balance" in src.columns:
        rz = src["rz_balance"].astype(float)
        d["rz_chg5"] = rz.pct_change(5) * 100
        d["rz_chg20"] = rz.pct_change(20) * 100
        d["rz_z"] = (rz - rz.rolling(120).mean()) / rz.rolling(120).std()
        d["rz_pct_float"] = src["rz_balance_pct_float"]
        d["rz_pct_float_chg20"] = src["rz_balance_pct_float"].diff(20)
    if "main_net_yi" in src.columns:
        mn = src["main_net_yi"].astype(float)
        d["main_net5"] = mn.rolling(5).sum()
        d["main_net20"] = mn.rolling(20).sum()
        d["main_net_ratio5"] = mn.rolling(5).sum() / d["amount"].rolling(5).sum() * 1e8 * 100
        d["main_pos_days20"] = (mn > 0).rolling(20).sum()
    if "all_net_pct" in src.columns:
        d["all_net_pct_ma5"] = src["all_net_pct"].rolling(5).mean()
    if "mkt_rz_balance_sh" in d.columns:
        d["mkt_margin_chg20"] = d["mkt_rz_balance_sh"].pct_change(20, fill_method=None) * 100
    if "block_amount" in d.columns and "float_mktcap" in d.columns:
        d["block_amt20_pct"] = (d["block_amount"].rolling(20).sum()
                                / d["float_mktcap"] * 100)
    if "lhb_net" in src.columns:
        d["lhb_net20"] = src["lhb_net"].rolling(20).sum()

    return d.replace([np.inf, -np.inf], np.nan)


# ──────────────────────────── ZigZag 波段真值 ────────────────────────────

def zigzag(price: pd.Series, pct: float = 0.15) -> tuple[list, list]:
    """ZigZag 拐点检测(与 301526 研究同法)。返回 (拐点列表, 波段区间列表)。"""
    p = price.dropna()
    if len(p) < 3:
        return [], []
    x = p.to_numpy(float)
    piv = [(0, x[0], "L")]
    direction, ext_i, ext_v = 1, 0, x[0]
    for i in range(1, len(x)):
        if direction > 0:
            if x[i] > ext_v:
                ext_i, ext_v = i, x[i]
            elif x[i] <= ext_v * (1 - pct):
                piv.append((ext_i, ext_v, "H"))
                direction, ext_i, ext_v = -1, i, x[i]
        else:
            if x[i] < ext_v:
                ext_i, ext_v = i, x[i]
            elif x[i] >= ext_v * (1 + pct):
                piv.append((ext_i, ext_v, "L"))
                direction, ext_i, ext_v = 1, i, x[i]
    piv.append((ext_i, ext_v, "H" if direction > 0 else "L"))
    # 去重相邻同向
    clean = [piv[0]]
    for q in piv[1:]:
        if q[2] == clean[-1][2]:
            keep = q if ((q[2] == "H" and q[1] > clean[-1][1])
                         or (q[2] == "L" and q[1] < clean[-1][1])) else clean[-1]
            clean[-1] = keep
        else:
            clean.append(q)
    swings = []
    for a, b in zip(clean, clean[1:]):
        swings.append({"t0": p.index[a[0]], "p0": a[1], "kind0": a[2],
                       "t1": p.index[b[0]], "p1": b[1], "kind1": b[2],
                       "ret_pct": (b[1] / a[1] - 1) * 100,
                       "days": (p.index[b[0]] - p.index[a[0]]).days})
    return clean, swings


def forward_return(c: pd.Series, n: int) -> pd.Series:
    """未来 n 日收益(仅用于研究标注, 绝不可作为特征)。"""
    return (c.shift(-n) / c - 1) * 100
