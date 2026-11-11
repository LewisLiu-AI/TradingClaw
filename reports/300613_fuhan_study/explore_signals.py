#!/usr/bin/env python3
"""信号探索: 哪些 T 日已知的特征对 T+1 起的未来收益真有预测力。

纪律:
  * 只用特征 T 日及之前的值; 标签是未来 n 日收益(仅用于研究, 绝不进策略)。
  * **分期看**: 全样本 IC 高但某期反向 = 不稳定, 不能进策略。
  * IC 用 Spearman(秩), 不假设线性。
"""
from __future__ import annotations

import numpy as np
import pandas as pd

import fuhan_lib as L

FEATS = [
    # 动量 / 趋势
    "ret5", "ret10", "ret20", "ret60",
    "dist_ma20", "dist_ma60", "ma20_slope", "ma60_slope",
    "new_high20", "new_high60",
    # 超买超卖 / 波动
    "rsi14", "atr_pct", "dd_high20", "dd_high60", "up_low20",
    # 量能
    "vol_ratio", "turnover", "turnover_ma5", "amplitude",
    # 大盘 / 相对
    "mkt_ret5", "mkt_ret20", "mkt_dd60", "rel_str20",
    # 两融(shift1)
    "rz_chg5", "rz_chg20", "rz_z", "rz_pct_float", "rz_pct_float_chg20",
    # 资金流(shift1)
    "main_net5", "main_net20", "main_net_ratio5", "main_pos_days20",
    "all_net_pct_ma5",
    # 大宗 / 龙虎榜 / 筹码
    "block_amt20_pct", "lhb_net20", "holder_num_chg",
    # 全市场两融
    "mkt_margin_chg20",
]
HORIZONS = (5, 10, 20, 60)


def ic_table(d: pd.DataFrame) -> pd.DataFrame:
    rows = []
    for f in FEATS:
        if f not in d.columns:
            continue
        x = d[f]
        if x.notna().sum() < 60 or x.nunique() < 3:
            continue
        rec = {"feat": f}
        for n in HORIZONS:
            y = L.forward_return(d["close"], n)
            m = x.notna() & y.notna()
            rec[f"IC{n}"] = x[m].corr(y[m], method="spearman") if m.sum() > 40 else np.nan
        # 分期
        for tag, (a, b) in (("A23-24", ("2023-01-01", "2024-12-31")),
                            ("B25", ("2025-01-01", "2025-12-31")),
                            ("C26", ("2026-01-01", "2026-09-11"))):
            sl = d.loc[a:b]
            y = L.forward_return(sl["close"], 20)
            m = sl[f].notna() & y.notna()
            rec[f"IC20_{tag}"] = (sl[f][m].corr(y[m], method="spearman")
                                  if m.sum() > 25 else np.nan)
        rec["n"] = int(x.notna().sum())
        rows.append(rec)
    t = pd.DataFrame(rows).set_index("feat")
    return t


def decile_edge(d: pd.DataFrame, feat: str, horizon: int = 20, q: int = 5) -> pd.DataFrame:
    """按特征排序分 q 组, 看各组的未来 horizon 日平均收益 —— 检验单调性。"""
    x = d[feat]
    y = L.forward_return(d["close"], horizon)
    m = x.notna() & y.notna()
    if m.sum() < 100:
        return pd.DataFrame()
    xv, yv = x[m], y[m]
    try:
        g = pd.qcut(xv, q, labels=False, duplicates="drop")
    except ValueError:
        return pd.DataFrame()
    out = pd.DataFrame({"g": g, "y": yv}).groupby("g")["y"].agg(["mean", "median", "count"])
    return out


def main() -> None:
    d = L.add_features(L.load_panel())
    d = d.loc["2023-04-01":]           # 等 MA120 热身
    print(f"样本: {d.index.min().date()} ~ {d.index.max().date()} ({len(d)} bars)\n")

    t = ic_table(d)
    # 按 |IC20| 排序
    cols = ["IC5", "IC10", "IC20", "IC60", "IC20_A23-24", "IC20_B25", "IC20_C26", "n"]
    t = t[cols]
    print("=== 特征 IC(Spearman) —— 按 |IC20| 降序 ===")
    print(t.reindex(t["IC20"].abs().sort_values(ascending=False).index).round(3).to_string())

    # 符号一致性: 全样本与三期同号 = 稳定
    sgn = np.sign(t["IC20"])
    stable = ((np.sign(t["IC20_A23-24"]) == sgn)
              & (np.sign(t["IC20_B25"]) == sgn)
              & (np.sign(t["IC20_C26"]) == sgn)) & (t["IC20"].abs() > 0.05)
    print("\n=== 三期同号且 |IC20|>0.05 的稳定特征 ===")
    print(t[stable].round(3).to_string() if stable.any() else "  （无）")

    print("\n=== 重点特征的分组未来 20 日收益(5 组) ===")
    for f in ["dist_ma20", "dd_high20", "rsi14", "turnover", "atr_pct",
              "main_net20", "rz_chg20", "mkt_dd60", "ret5"]:
        if f not in d.columns:
            continue
        ed = decile_edge(d, f, 20)
        if ed.empty:
            continue
        print(f"\n  [{f}]")
        print(ed.round(2).to_string())
    t.to_csv("results_ic.csv", encoding="utf-8-sig")
    print("\n已写 results_ic.csv")


if __name__ == "__main__":
    main()
