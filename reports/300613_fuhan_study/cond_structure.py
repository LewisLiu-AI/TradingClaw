#!/usr/bin/env python3
"""条件结构分析: 均值回归的收益是否依赖于"中期趋势状态"。

问题: 单纯"跌了就买"在 2025-02→04(-40%) 和 2026-01→03(-25%) 会连续加仓越亏越多。
所以要先回答: 回归边缘在各趋势状态下是否一致? 这决定策略要不要加趋势闸门。
"""
from __future__ import annotations

import numpy as np
import pandas as pd

import fuhan_lib as L


def cond_table(d: pd.DataFrame, feat: str, horizon: int = 20, nbins: int = 4) -> pd.DataFrame:
    """按 中期趋势状态 × 特征分位 两维看未来 horizon 日平均收益。"""
    y = L.forward_return(d["close"], horizon)
    reg = np.where(d["close"] > d["ma120"], "上升(>MA120)",
                   np.where(d["close"] > d["ma60"], "震荡(MA60~MA120)", "下跌(<MA60)"))
    out = []
    for rname in ("上升(>MA120)", "震荡(MA60~MA120)", "下跌(<MA60)"):
        m = (reg == rname) & d[feat].notna() & y.notna()
        if m.sum() < 40:
            continue
        xv, yv = d[feat][m], y[m]
        try:
            g = pd.qcut(xv, nbins, labels=False, duplicates="drop")
        except ValueError:
            continue
        t = pd.DataFrame({"g": g, "y": yv}).groupby("g")["y"].agg(["mean", "median", "count"])
        t["regime"] = rname
        out.append(t.reset_index())
    return pd.concat(out, ignore_index=True) if out else pd.DataFrame()


def main() -> None:
    d = L.add_features(L.load_panel()).loc["2023-04-01":]
    print(f"样本 {d.index.min().date()} ~ {d.index.max().date()} ({len(d)} bars)")

    print("\n" + "=" * 78)
    print("A. 各趋势状态下的样本与基准收益")
    print("=" * 78)
    reg = np.where(d["close"] > d["ma120"], "上升(>MA120)",
                   np.where(d["close"] > d["ma60"], "震荡(MA60~MA120)", "下跌(<MA60)"))
    d["regime"] = reg
    for r in ("上升(>MA120)", "震荡(MA60~MA120)", "下跌(<MA60)"):
        s = d[d["regime"] == r]
        if len(s) == 0:
            continue
        fwd = L.forward_return(d["close"], 20)[d["regime"] == r].dropna()
        print(f"  {r:<18} {len(s):>4} bars  未来20日均值 {fwd.mean():>6.2f}%  中位 {fwd.median():>6.2f}%  "
              f"正比例 {(fwd > 0).mean() * 100:>5.1f}%")

    print("\n" + "=" * 78)
    print("B. 趋势状态 × 超卖程度 → 未来20日平均收益(检验回归边缘是否依赖趋势)")
    print("=" * 78)
    for feat in ("dist_ma20", "dd_high20", "rsi14"):
        t = cond_table(d, feat, 20, 4)
        if t.empty:
            continue
        piv = t.pivot(index="regime", columns="g", values="mean")
        cnt = t.pivot(index="regime", columns="g", values="count")
        print(f"\n  [{feat}] 未来20日平均收益% (低分位=更超卖)")
        print(piv.round(2).to_string())
        print(f"  组内样本数:")
        print(cnt.to_string())

    print("\n" + "=" * 78)
    print("C. 独立验证: dist_ma20 分位 × 趋势状态 的胜率(未来20日>0)")
    print("=" * 78)
    y = L.forward_return(d["close"], 20)
    for r in ("上升(>MA120)", "下跌(<MA60)"):
        m = d["regime"] == r
        xv, yv = d["dist_ma20"][m], y[m]
        mm = xv.notna() & yv.notna()
        if mm.sum() < 40:
            continue
        q = pd.qcut(xv[mm], 4, labels=False, duplicates="drop")
        tt = pd.DataFrame({"q": q, "win": (yv[mm] > 0), "y": yv[mm]}).groupby("q").agg(
            win_rate=("win", "mean"), mean_ret=("y", "mean"), n=("y", "size"))
        print(f"\n  {r}:")
        print(tt.round(3).to_string())

    print("\n" + "=" * 78)
    print("D. 融资余额占比变化(rz_pct_float_chg20) —— 唯一三期同号的正 IC 特征")
    print("=" * 78)
    t = cond_table(d, "rz_pct_float_chg20", 20, 4)
    if not t.empty:
        print(t.pivot(index="regime", columns="g", values="mean").round(2).to_string())
    print("\n  分期 IC20 (验证是否只是非平稳水平量的假象):")
    for tag, (a, b) in (("2023-24", ("2023-01-01", "2024-12-31")),
                        ("2025", ("2025-01-01", "2025-12-31")),
                        ("2026", ("2026-01-01", "2026-09-11"))):
        s = d.loc[a:b]
        yy = L.forward_return(s["close"], 20)
        for f in ("rz_pct_float", "rz_pct_float_chg20"):
            mm = s[f].notna() & yy.notna()
            print(f"    {tag:<8} {f:<20} IC20 = {s[f][mm].corr(yy[mm], method='spearman'):+.3f}  (n={mm.sum()})")

    print("\n" + "=" * 78)
    print("E. 完美前瞻上限: ZigZag(15%) 逐段买卖的理论收益")
    print("=" * 78)
    for tag, (a, b) in (("2025+2026", ("2025-01-01", "2026-09-11")),
                        ("全样本", ("2023-04-03", "2026-09-11"))):
        s = d["close"].loc[a:b]
        _, sw = L.zigzag(s, 0.15)
        up = [w["ret_pct"] for w in sw if w["ret_pct"] > 0]
        dn = [w["ret_pct"] for w in sw if w["ret_pct"] <= 0]
        comp = np.prod([1 + r / 100 for r in up]) - 1
        print(f"  {tag:<10} 上行段 {len(up):>2}个 合计(简单) {sum(up):>7.1f}%  复利 {comp * 100:>8.1f}%  |  "
              f"下行段 {len(dn):>2}个 合计 {sum(dn):>7.1f}%  |  买入持有 {(s.iloc[-1] / s.iloc[0] - 1) * 100:>7.1f}%")


if __name__ == "__main__":
    main()
