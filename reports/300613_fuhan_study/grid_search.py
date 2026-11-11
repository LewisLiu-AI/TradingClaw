#!/usr/bin/env python3
"""参数网格: 入场(dd_high20) × 出场(回归目标 / 追踪止损) × 闸门。

目的不是找单一最优点, 而是找**平台**(邻域内表现一致)。单点最优在 827 根 K 线上
几乎必然是噪声; 平台才说明结构真实。同时输出分期表现, 用于后续 walk-forward。
"""
from __future__ import annotations

import itertools
import warnings

import numpy as np
import pandas as pd

warnings.filterwarnings("ignore")

import fuhan_lib as L
from reversion_strategy import RParams, build, run, target_position

WINDOWS = {
    "全样本": (None, None),
    "2024-25": ("2024-01-01", "2025-12-31"),
    "2025-26": ("2025-01-01", "2026-09-11"),
    "2026YTD": ("2026-01-01", "2026-09-11"),
    "早期23-24": ("2023-04-03", "2024-12-31"),
}


def main() -> None:
    d = build(L.load_panel())
    rows = []
    grid = itertools.product(
        (-15.0, -18.0, -20.0, -22.0, -25.0),        # entry dd_high20
        (6.0, 10.0, 14.0, 18.0, 999.0),             # exit dist_ma20
        (0.0, 2.0, 2.5, 3.0),                       # trail_atr
        (0, 60, 120, 250),                          # gate_ma (0=无闸门)
    )
    for e, x, tr, gm in grid:
        p = RParams(entry_mode="dd", entry_thresh=e, exit_dist=x,
                    trail_atr=tr, gate_ma=gm, hard_stop=True)
        base = None
        rec = {"entry": e, "exit": x, "trail": tr, "gate": gm}
        for tag, (a, b) in WINDOWS.items():
            r = run(d, p, a, b)
            m = r["metrics"]
            rec[f"收益_{tag}"] = m["total_return_pct"]
            rec[f"回撤_{tag}"] = m["max_drawdown_pct"]
            rec[f"交易_{tag}"] = m["n_trades"]
            if tag == "全样本":
                rec["Sharpe"] = m["sharpe"]
                rec["Calmar"] = m["calmar"]
                rec["持有收益"] = r["bh"]["total_return_pct"]
                base = r["bh"]["total_return_pct"]
                rec["捕获率"] = m["total_return_pct"] / base if base > 0 else np.nan
        rows.append(rec)

    t = pd.DataFrame(rows)
    t.to_csv("results_grid.csv", index=False, encoding="utf-8-sig")
    print(f"网格 {len(t)} 组, 已写 results_grid.csv\n")

    show = ["entry", "exit", "trail", "gate", "收益_全样本", "回撤_全样本", "交易_全样本",
            "Sharpe", "Calmar", "收益_23-24" if False else "收益_早期23-24",
            "收益_2024-25", "收益_2025-26", "收益_2026YTD"]
    pd.set_option("display.width", 220)

    print("=== 按全样本收益 top 20 ===")
    print(t.nlargest(20, "收益_全样本")[show].round(1).to_string(index=False))

    print("\n=== 按 2025-26 收益 top 20 ===")
    print(t.nlargest(20, "收益_2025-26")[show].round(1).to_string(index=False))

    print("\n=== 平台检验: 固定 trail=0(无追踪), 看 entry × exit × gate 的收益率矩阵 ===")
    for gm in (60, 120, 250):
        s = t[(t["trail"] == 0.0) & (t["gate"] == gm)]
        print(f"\n  gate_ma={gm}  全样本收益% (行=entry dd_high20, 列=exit dist_ma20)")
        print(s.pivot(index="entry", columns="exit", values="收益_全样本").round(1).to_string())
        print(f"  gate_ma={gm}  2025-26 收益%")
        print(s.pivot(index="entry", columns="exit", values="收益_2025-26").round(1).to_string())
        print(f"  gate_ma={gm}  2025-26 最大回撤%")
        print(s.pivot(index="entry", columns="exit", values="回撤_2025-26").round(1).to_string())
        print(f"  gate_ma={gm}  全样本交易数")
        print(s.pivot(index="entry", columns="exit", values="交易_全样本").round(0).to_string())


if __name__ == "__main__":
    main()
