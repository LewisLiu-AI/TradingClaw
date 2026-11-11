#!/usr/bin/env python3
"""出场边界稳健性: 上一轮发现 exit=10/12 → 回撤 -20.9%, 但 exit=14/18 → -62%。
这是**悬崖不是平台** —— 取决于 2023-04 那笔能否被"dist_ma20 达 +12%"解套。
悬崖参数不可实盘。本脚本检验: 加一个廉价的保护性止损/时间止损, 能否把悬崖填成平台。

判据: 在 exit ∈ {9..20} 与 stop ∈ {0, 10%, 12%, 15%} 的整个区域里, 回撤是否都被压在
同一量级 —— 若是, 则该配置对出场参数不敏感, 可以上线。
"""
from __future__ import annotations

import itertools
import warnings

import numpy as np
import pandas as pd

warnings.filterwarnings("ignore")

import fuhan_lib as L
from reversion_strategy import RParams, build, run

WINDOWS = {"全样本": (None, None), "2025-26": ("2025-01-01", "2026-09-11")}


def main() -> None:
    d = build(L.load_panel())
    rows = []
    for e, x, sl, ts in itertools.product(
            (-22.0, -20.0), (9.0, 10.0, 11.0, 12.0, 14.0, 16.0, 18.0, 20.0),
            (0.0, 0.10, 0.12, 0.15), (0, 90)):
        p = RParams(entry_mode="dd", entry_thresh=e, exit_dist=x, stop_loss=sl,
                    time_stop=ts, gate_ma=0, trail_atr=0.0, min_hold=0)
        rec = {"entry": e, "exit": x, "stop": sl, "tstop": ts}
        for tag, (a, b) in WINDOWS.items():
            r = run(d, p, a, b)
            m = r["metrics"]
            rec[f"收益_{tag}"] = m["total_return_pct"]
            rec[f"回撤_{tag}"] = m["max_drawdown_pct"]
            rec[f"交易_{tag}"] = m["n_trades"]
            if tag == "全样本":
                rec["Sharpe"] = m["sharpe"]
                rec["Calmar"] = m["calmar"]
                rec["最差单笔"] = min([t["ret"] for t in r["trades"]], default=np.nan) * 100
        rows.append(rec)
    t = pd.DataFrame(rows)
    t.to_csv("results_exit_robust.csv", index=False, encoding="utf-8-sig")
    pd.set_option("display.width", 250)

    for e in (-22.0, -20.0):
        for ts in (0, 90):
            print("=" * 100)
            print(f"entry={e}  time_stop={ts}天  —— 行=exit阈值, 列=stop_loss")
            print("=" * 100)
            s = t[(t["entry"] == e) & (t["tstop"] == ts)]
            for met, lab in (("收益_全样本", "全样本收益%"), ("回撤_全样本", "全样本最大回撤%"),
                             ("收益_2025-26", "2025-26收益%"), ("最差单笔", "最差单笔%")):
                print(f"\n  [{lab}]")
                print(s.pivot(index="exit", columns="stop", values=met).round(1).to_string())
    print("\n=== 全样本: 每个 stop 下的 回撤区间(越小越稳) ===")
    for e in (-22.0, -20.0):
        for sl in (0.0, 0.10, 0.12, 0.15):
            s = t[(t["entry"] == e) & (t["stop"] == sl) & (t["tstop"] == 0)]
            print(f"  entry={e} stop={sl:.2f}: 回撤 最差 {s['回撤_全样本'].min():>6.1f}% / "
                  f"中位 {s['回撤_全样本'].median():>6.1f}% / 最好 {s['回撤_全样本'].max():>6.1f}% | "
                  f"收益 最差 {s['收益_全样本'].min():>6.1f}% / 中位 {s['收益_全样本'].median():>6.1f}% / "
                  f"最好 {s['收益_全样本'].max():>6.1f}%")


if __name__ == "__main__":
    main()
