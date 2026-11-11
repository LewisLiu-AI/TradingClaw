#!/usr/bin/env python3
"""跨标的泛化性检验 —— 判断"深回撤抄底 + 回归达标离场"是普适结构还是富瀚微专属。

为什么必须做: 301526 研究的教训是"定制规则搬到 19 只同类标的上捕获率中位仅 0.36"。
一条只在单一标的上有效的规则没有实用价值, 必须看它在同类标的上是否也成立。

对标池: 301526 研究缓存的 20 只半导体/电子同类股(2024-06-03~2026-09-11, 556 bars),
       外加富瀚微本身。**样本外**: 这些标的从未参与本策略的参数选择。
"""
from __future__ import annotations

import warnings
from pathlib import Path

import numpy as np
import pandas as pd

warnings.filterwarnings("ignore")

import fuhan_lib as L
from reversion_strategy import RParams, build, run
from swing_strategy import backtest

PEERS = Path(__file__).parent.parent / "301526_swing_study" / "data" / "peers"
FINAL = RParams(entry_mode="dd", entry_thresh=-22.0, exit_dist=12.0, stop_loss=0.10,
                time_stop=90, gate_ma=0, trail_atr=0.0, min_hold=0)


def load_peer(path: Path) -> pd.DataFrame | None:
    d = pd.read_csv(path)
    dc = next((c for c in d.columns if c.lower() in ("date", "日期", "trade_date")), None)
    if dc is None:
        return None
    d[dc] = pd.to_datetime(d[dc])
    d = d.set_index(dc).sort_index()
    if not {"open", "high", "low", "close", "volume"} <= set(d.columns):
        return None
    return d[["open", "high", "low", "close", "volume"]].apply(
        pd.to_numeric, errors="coerce").dropna()


def evaluate(d: pd.DataFrame, p: RParams, start: str | None = None,
             end: str | None = None) -> dict:
    dd = build(d)
    sub = dd if not (start or end) else dd.loc[start:end]
    r = run(sub, p)
    bh = backtest(sub, pd.Series(1.0, index=sub.index))
    m, b = r["metrics"], bh["metrics"]
    return {"收益%": m["total_return_pct"], "持有%": b["total_return_pct"],
            "回撤%": m["max_drawdown_pct"], "持有回撤%": b["max_drawdown_pct"],
            "Sharpe": m["sharpe"], "Calmar": m["calmar"], "交易": m["n_trades"],
            "胜率%": m["win_rate_pct"],
            "捕获率": m["total_return_pct"] / b["total_return_pct"] if b["total_return_pct"] > 0 else np.nan}


# 与 peer 缓存完全对齐的共同窗口(peer 只有 556 bars)
COMMON = ("2024-06-03", "2026-09-11")


def main() -> None:
    rows = []
    own = load_peer(Path(__file__).parent / "data" / "px_qfq.csv")
    if own is not None:
        for tag, (a, b) in (("300613 富瀚微(共同窗口)", COMMON),
                            ("300613 富瀚微(全样本)", (None, None))):
            rec = evaluate(own, FINAL, a, b)
            rec["标的"] = tag
            rows.append(rec)
    if PEERS.exists():
        for f in sorted(PEERS.glob("*.csv")):
            d = load_peer(f)
            if d is None or len(d) < 120:
                continue
            try:
                rec = evaluate(d, FINAL, *COMMON)
            except Exception as exc:  # noqa: BLE001
                print(f"  {f.stem}: {type(exc).__name__}: {exc}")
                continue
            rec["标的"] = f.stem
            rows.append(rec)
    t = pd.DataFrame(rows).set_index("标的")
    t = t.sort_values("捕获率", ascending=False)
    pd.set_option("display.width", 200)
    print(f"\n=== 跨 {len(t)} 只标的: 同一套冻结参数, 同一窗口 2024-06-03~2026-09-11 ===")
    print(t.round(2).to_string())
    print(f"\n  捕获率(策略/买入持有) 中位 {t['捕获率'].median():.2f}  "
          f"均值 {t['捕获率'].mean():.2f}")
    print(f"  跑赢买入持有: {(t['收益%'] > t['持有%']).sum()}/{len(t)}")
    print(f"  回撤改善    : {(t['回撤%'] > t['持有回撤%']).sum()}/{len(t)}")
    print(f"  正收益      : {(t['收益%'] > 0).sum()}/{len(t)}")
    t.to_csv("results_portability.csv", encoding="utf-8-sig")
    print("\n已写 results_portability.csv")

    # 分解: 策略收益为正 vs 为负的标的, 差异在哪个环节
    print("\n=== 分解: 胜率与交易数 ===")
    print(f"  交易数中位 {t['交易'].median():.0f}  胜率中位 {t['胜率%'].median():.0f}%")


if __name__ == "__main__":
    main()
