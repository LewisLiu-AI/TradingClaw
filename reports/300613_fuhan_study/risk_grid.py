#!/usr/bin/env python3
"""尾部风控网格: 在入场 dd_high20 的平台上, 测单笔止损/时间止损/最短持仓的作用。

动机: 没有任何止损的版本赔率最高, 但依赖"反弹解套" —— exit=14 的版本在 2023 熊市里
单笔 -39.8%、持有 466 天、权益回撤 -62%。必须用一个便宜的尾部保险换掉这个风险。
"""
from __future__ import annotations

import itertools
import warnings

import numpy as np
import pandas as pd

warnings.filterwarnings("ignore")

import fuhan_lib as L
from reversion_strategy import RParams, build, run

WINDOWS = {
    "全样本": (None, None),
    "早期23-24": ("2023-04-03", "2024-12-31"),
    "2025-26": ("2025-01-01", "2026-09-11"),
    "2026YTD": ("2026-01-01", "2026-09-11"),
}


def main() -> None:
    d = build(L.load_panel())
    rows = []
    for e, x, sl, ts, mh in itertools.product(
            (-20.0, -22.0, -25.0),          # entry dd_high20
            (8.0, 10.0, 12.0),              # exit dist_ma20
            (0.0, 0.12, 0.15, 0.18, 0.22),  # stop_loss
            (0, 60, 120),                   # time_stop(自然日)
            (0, 3)):                        # min_hold
        p = RParams(entry_mode="dd", entry_thresh=e, exit_dist=x, stop_loss=sl,
                    time_stop=ts, min_hold=mh, trail_atr=0.0, gate_ma=0)
        rec = {"entry": e, "exit": x, "stop": sl, "tstop": ts, "minhold": mh}
        for tag, (a, b) in WINDOWS.items():
            r = run(d, p, a, b)
            m = r["metrics"]
            rec[f"收益_{tag}"] = m["total_return_pct"]
            rec[f"回撤_{tag}"] = m["max_drawdown_pct"]
            rec[f"交易_{tag}"] = m["n_trades"]
            if tag == "全样本":
                rec["Sharpe"] = m["sharpe"]
                rec["Calmar"] = m["calmar"]
                rec["盈亏比"] = m["profit_factor"]
                rec["胜率"] = m["win_rate_pct"]
                rec["持有收益"] = r["bh"]["total_return_pct"]
                rec["最差单笔"] = min([t["ret"] for t in r["trades"]], default=np.nan) * 100
                rec["捕获率"] = m["total_return_pct"] / r["bh"]["total_return_pct"]
        rows.append(rec)
    t = pd.DataFrame(rows)
    t.to_csv("results_risk_grid.csv", index=False, encoding="utf-8-sig")
    pd.set_option("display.width", 250)
    show = ["entry", "exit", "stop", "tstop", "minhold", "收益_全样本", "回撤_全样本",
            "交易_全样本", "Sharpe", "Calmar", "胜率", "盈亏比", "最差单笔",
            "收益_早期23-24", "收益_2025-26", "收益_2026YTD"]
    print(f"网格 {len(t)} 组 → results_risk_grid.csv\n")
    print("=== 按 Calmar(收益/回撤) top 25 ===")
    t2 = t.assign(_c=t["Calmar"])
    print(t2.nlargest(25, "_c")[show].round(2).to_string(index=False))
    print("\n=== 按全样本收益 top 15 ===")
    print(t.nlargest(15, "收益_全样本")[show].round(2).to_string(index=False))

    print("\n=== 止损的作用 (entry=-22, exit=10, 无时间止损, minhold=0) ===")
    s = t[(t["entry"] == -22.0) & (t["exit"] == 10.0) & (t["tstop"] == 0) & (t["minhold"] == 0)]
    print(s[["stop", "收益_全样本", "回撤_全样本", "最差单笔", "交易_全样本", "Sharpe",
             "Calmar", "收益_2025-26"]].sort_values("stop").round(2).to_string(index=False))
    print("\n=== 时间止损的作用 ===")
    s = t[(t["entry"] == -22.0) & (t["exit"] == 10.0) & (t["stop"] == 0.0) & (t["minhold"] == 0)]
    print(s[["tstop", "收益_全样本", "回撤_全样本", "最差单笔", "交易_全样本", "Sharpe",
             "Calmar", "收益_2025-26"]].sort_values("tstop").round(2).to_string(index=False))
    print("\n=== exit 阈值在含止损下的表现 (entry=-22, stop=0.15) ===")
    s = t[(t["entry"] == -22.0) & (t["stop"] == 0.15) & (t["tstop"] == 0) & (t["minhold"] == 0)]
    print(s[["exit", "收益_全样本", "回撤_全样本", "最差单笔", "交易_全样本", "Sharpe",
             "Calmar", "收益_2025-26"]].sort_values("exit").round(2).to_string(index=False))


if __name__ == "__main__":
    main()
