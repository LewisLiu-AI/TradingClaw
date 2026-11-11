#!/usr/bin/env python3
"""波段底部的画像: 用 ZigZag 真值反查"底部长什么样", 作为入场条件的经验依据。

方法: 对每个 ZigZag 底部, 记录当日各特征值 → 得到底部的特征分布;
      对比全样本分布, 看哪些条件能高召回低误报地框住底部。
这是**设计依据**, 不是拟合参数: 只用来确定"用哪些变量、大致什么区间"。
"""
from __future__ import annotations

import numpy as np
import pandas as pd

import fuhan_lib as L

SHOW = ["dist_ma20", "dist_ma60", "dd_high20", "dd_high60", "rsi14", "ret5", "ret20",
        "atr_pct", "vol_ratio", "turnover", "mkt_ret5", "mkt_ret20", "mkt_dd60",
        "rz_pct_float_chg20", "main_net20"]


def main() -> None:
    d = L.add_features(L.load_panel()).loc["2023-04-03":]
    c = d["close"]

    for zz in (0.15, 0.20):
        _, sw = L.zigzag(c, zz)
        # 底部 = kind1 == "L" 的终点
        bottoms = [w["t1"] for w in sw if w["kind1"] == "L"]
        # 只看涨幅 >= 20% 的上行段, 它们的起点是"值得抓的底"
        big_up = [w for w in sw if w["kind1"] == "H" and w["ret_pct"] >= 20.0]
        big_bottoms = [w["t0"] for w in big_up]
        print("=" * 90)
        print(f"ZigZag {zz:.0%} | 波段 {len(sw)} 段 | 底部 {len(bottoms)} 个 | "
              f"涨幅>=20% 的上行段 {len(big_up)} 个")
        print("=" * 90)
        print(f"\n[涨幅>=20%上行段的起点] 特征值 (n={len(big_bottoms)}):")
        sub = d.loc[[t for t in big_bottoms if t in d.index], SHOW]
        print(sub.round(1).to_string())

        print(f"\n[大底 vs 全样本 vs 顶部] 中位数对比:")
        tops = [w["t1"] for w in sw if w["kind1"] == "H" and w["ret_pct"] <= -15.0]
        rows = {"大底(>=20%上行起点)": d.loc[[t for t in big_bottoms if t in d.index], SHOW].median(),
                "大跌前顶(<=-15%下行起点)": d.loc[[w["t0"] for w in sw
                                            if w["kind1"] == "L" and w["ret_pct"] <= -15.0
                                            and w["t0"] in d.index], SHOW].median(),
                "全样本": d[SHOW].median()}
        print(pd.DataFrame(rows).round(1).to_string())

        # 覆盖率: 用简单条件能框住多少个"值得抓的底"
        print(f"\n[条件覆盖检验] 各条件命中的底部数 / 全样本命中率:")
        conds = {
            "dist_ma20 < -8": d["dist_ma20"] < -8,
            "dist_ma20 < -12": d["dist_ma20"] < -12,
            "dd_high20 < -20": d["dd_high20"] < -20,
            "dd_high20 < -25": d["dd_high20"] < -25,
            "rsi14 < 35": d["rsi14"] < 35,
            "close>MA120 & dist_ma20<-8": (c > d["ma120"]) & (d["dist_ma20"] < -8),
            "close>MA120 & dist_ma20<-12": (c > d["ma120"]) & (d["dist_ma20"] < -12),
            "close>MA60 & dist_ma20<-10": (c > d["ma60"]) & (d["dist_ma20"] < -10),
            "创业板指>MA60 & dist_ma20<-10": (d["idx_cyb"] > d["idx_cyb"].rolling(60).mean())
                                              & (d["dist_ma20"] < -10),
            "创业板指>MA60 & dd_high20<-20": (d["idx_cyb"] > d["idx_cyb"].rolling(60).mean())
                                              & (d["dd_high20"] < -20),
            "dist_ma20<-10 & 无闸门": d["dist_ma20"] < -10,
        }
        for name, m in conds.items():
            hit = sum(1 for t in big_bottoms if t in d.index and bool(m.loc[t]))
            print(f"   {name:<34} 命中 {hit:>2}/{len(big_bottoms)} 个底   "
                  f"全样本占 {(m.mean() * 100):>5.1f}%")

        # 进一步: 条件命中后, 未来 20/40 日收益
        print(f"\n[条件命中后的未来收益] (20/40 日, 平均/胜率):")
        y20 = L.forward_return(c, 20)
        y40 = L.forward_return(c, 40)
        for name, m in conds.items():
            mm = m & y20.notna() & y40.notna()
            if mm.sum() < 10:
                print(f"   {name:<34} n={mm.sum():>3} (样本不足)")
                continue
            print(f"   {name:<34} n={mm.sum():>3}  20日 {y20[mm].mean():>6.2f}%/{100 * (y20[mm] > 0).mean():>4.0f}%  "
                  f"40日 {y40[mm].mean():>7.2f}%/{100 * (y40[mm] > 0).mean():>4.0f}%  "
                  f"中位20 {y20[mm].median():>6.2f}%")


if __name__ == "__main__":
    main()
