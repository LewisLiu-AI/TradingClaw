#!/usr/bin/env python3
"""稳健性验证: (1) 交易明细与在场时间 (2) 独立实现交叉验证
(3) 分窗口 walk-forward (4) 置换检验 (5) 成本敏感性。

为什么必须做:
  * 参数是从 400+ 组网格里挑的, 单点最优在 827 根 K 线上极易是噪声。
  * "回归达标离场"有一个机制性隐患: dist_ma20 = close/MA20-1, 当价格横盘而 MA20 下行时
    该指标会自己涨上去, 于是出场可能来自"均线下靠"而非真实反弹。必须看清。
  * 独立实现能暴露状态机里的符号/时序错误(301526 研究正是靠这步抓到一个符号错误)。
"""
from __future__ import annotations

import warnings

import numpy as np
import pandas as pd

warnings.filterwarnings("ignore")

import fuhan_lib as L
from reversion_strategy import RParams, build, run, target_position

CANDS = {
    "A: dd-22/exit12": dict(entry_thresh=-22.0, exit_dist=12.0),
    "B: dd-22/exit10": dict(entry_thresh=-22.0, exit_dist=10.0),
    "C: dd-20/exit12/stop12": dict(entry_thresh=-20.0, exit_dist=12.0, stop_loss=0.12),
    "D: dd-25/exit12": dict(entry_thresh=-25.0, exit_dist=12.0),
    "E: dd-20/exit18/trail3": dict(entry_thresh=-20.0, exit_dist=18.0, trail_atr=3.0),
}


def params(kw: dict) -> RParams:
    base = dict(entry_mode="dd", gate_ma=0, trail_atr=0.0, stop_loss=0.0,
                time_stop=0, min_hold=0)
    base.update(kw)
    return RParams(**base)


# ── 独立实现: 向量化的"入场→出场"配对(不复用状态机), 用于交叉验证 ──
def independent_backtest(d: pd.DataFrame, entry_thresh: float, exit_dist: float,
                         initial: float = 1e6) -> dict:
    """不依赖 swing_strategy 的执行引擎: 简单逐日循环, 同样的 T→T+1 时序与成本。"""
    COMM, STAMP, TRANS, SLIP = 0.00025, 0.0005, 0.00001, 0.001
    op = d["open"].to_numpy(float)
    cl = d["close"].to_numpy(float)
    dd = d["dd_high20"].to_numpy(float)
    dm = d["dist_ma20"].to_numpy(float)
    prev = np.r_[np.nan, cl[:-1]]
    cash, sh = initial, 0.0
    eqs, n_tr, wins, losses = [], 0, 0, 0
    holding, epx = False, 0.0
    by = []           # 每笔收益
    for i in range(len(d)):
        if i > 0:
            # T-1 收盘的信号 → T 日开盘执行
            if not holding and np.isfinite(dd[i - 1]) and dd[i - 1] < entry_thresh:
                chg = op[i] / prev[i] - 1 if np.isfinite(prev[i]) else 0.0
                if chg <= 0.199:
                    px = op[i] * (1 + SLIP)
                    sh = np.floor(cash / (px * (1 + COMM + TRANS)))
                    cash -= sh * px * (1 + COMM + TRANS)
                    holding, epx, i_entry = True, px, i
            elif holding and np.isfinite(dm[i - 1]) and dm[i - 1] > exit_dist:
                chg = op[i] / prev[i] - 1 if np.isfinite(prev[i]) else 0.0
                if chg >= -0.199:
                    px = op[i] * (1 - SLIP)
                    cash += sh * px * (1 - COMM - STAMP - TRANS)
                    r = px / epx - 1
                    by.append(r)
                    wins += r > 0
                    losses += r <= 0
                    sh, holding = 0.0, False
        eqs.append(cash + sh * cl[i])
    eq = pd.Series(eqs, index=d.index)
    ret = eq.pct_change().fillna(0)
    yrs = len(eq) / 252
    return {"total_return_pct": (eq.iloc[-1] / eq.iloc[0] - 1) * 100,
            "max_drawdown_pct": (eq / eq.cummax() - 1).min() * 100,
            "n_trades": len(by), "win_rate": wins / len(by) * 100 if by else np.nan,
            "sharpe": (ret.mean() * 252 - 0.02) / (ret.std() * np.sqrt(252)) if ret.std() > 0 else np.nan}


def main() -> None:
    d = build(L.load_panel())
    print("=" * 100)
    print("1. 候选配置的交易明细 / 在场时间 / 分窗口")
    print("=" * 100)
    for name, kw in CANDS.items():
        p = params(kw)
        full = run(d, p)
        pos = full["pos"]
        in_mkt = (pos > 0).mean() * 100
        m = full["metrics"]
        print(f"\n### {name}  ({kw})")
        print(f"  全样本: 策略 {m['total_return_pct']:>7.1f}%  回撤 {m['max_drawdown_pct']:>6.1f}%  "
              f"Sharpe {m['sharpe']:.2f}  Calmar {m['calmar']:.2f}  {m['n_trades']} 笔  "
              f"在场 {in_mkt:.1f}%  买入持有 {full['bh']['total_return_pct']:>6.1f}%")
        tr = pd.DataFrame(full["trades"])
        if len(tr):
            tr["entry"] = tr["entry"].dt.date
            tr["exit"] = tr["exit"].dt.date
            for t in tr.itertuples():
                print(f"      {t.entry} → {t.exit}  {t.ret*100:>7.1f}%  {t.hold_days:>4}天")

    print("\n" + "=" * 100)
    print("2. 独立实现交叉验证(不复用状态机/执行引擎)")
    print("=" * 100)
    print(f"  {'配置':<26}{'状态机收益%':>12}{'独立收益%':>12}{'状态机回撤%':>14}{'独立回撤%':>12}{'状态机笔':>10}{'独立笔':>8}")
    for name, kw in CANDS.items():
        if "trail_atr" in kw or "stop_loss" in kw:
            continue          # 独立实现只覆盖纯 entry/exit 版本
        a = run(d, params(kw))
        b = independent_backtest(d, kw["entry_thresh"], kw["exit_dist"])
        print(f"  {name:<26}{a['metrics']['total_return_pct']:>12.1f}{b['total_return_pct']:>12.1f}"
              f"{a['metrics']['max_drawdown_pct']:>14.1f}{b['max_drawdown_pct']:>12.1f}"
              f"{a['metrics']['n_trades']:>10}{b['n_trades']:>8}")

    print("\n" + "=" * 100)
    print("3. 出场机制诊断: 出场前 40 日里, 价格涨了多少 vs MA20 降了多少")
    print("=" * 100)
    for name, kw in CANDS.items():
        if "trail_atr" in kw:
            continue
        p = params(kw)
        pos, why = target_position(d, p)
        tr = pd.DataFrame(run(d, p)["trades"])
        if not len(tr):
            continue
        print(f"\n  {name}:")
        for t in tr.itertuples():
            i1 = d.index.get_loc(t.exit)
            i0 = d.index.get_loc(t.entry)
            if i1 - 40 >= 0:
                # 出场日相对 40 日前: 价格变化 与 MA20 变化
                c0, c1 = d["close"].iloc[i1 - 40], d["close"].iloc[i1]
                m0, m1 = d["ma20"].iloc[i1 - 40], d["ma20"].iloc[i1]
                # 若价格不动, MA20 需下降多少才能让 dist_ma20 达标
                need = (c1 / (1 + kw["exit_dist"] / 100)) / m0 - 1
                tag = "价格基本没涨(靠MA20下靠)" if abs(c1 / c0 - 1) < 0.05 else "真实上涨"
                print(f"      {t.entry}→{t.exit}  持仓收益 {t.ret*100:>6.1f}%  近40日价格 {c0:>6.2f}→{c1:>6.2f}"
                      f" ({(c1/c0-1)*100:>6.1f}%)  MA20 {m0:>6.2f}→{m1:>6.2f} ({(m1/m0-1)*100:>6.1f}%)  {tag}")

    print("\n" + "=" * 100)
    print("4. 滚动 walk-forward: 每 6 个月一段, 逐段对比(参数完全不重估, 冻结)")
    print("=" * 100)
    segs = []
    for y0, y1 in ((2023, 2023), (2024, 2024), (2025, 2025), (2026, 2026)):
        for (a, b) in ((f"{y0}-01-01", f"{y0}-06-30"), (f"{y0}-07-01", f"{y0}-12-31")):
            if y1 == 2026 and a > "2026-09-11":
                continue
            segs.append((a, min(b, "2026-09-11")))
    hdr = f"  {'配置':<26}" + "".join(f"{a[2:7]}{'>' if False else '':>8}" for a, _ in segs)
    print(hdr)
    for name, kw in CANDS.items():
        p = params(kw)
        cells = []
        for a, b in segs:
            r = run(d, p, a, b)
            cells.append(f"{r['metrics']['total_return_pct']:>9.1f}")
        print(f"  {name:<26}" + "".join(cells))
    print(f"  {'买入持有':<26}" + "".join(
        f"{run(d, params(CANDS['A: dd-22/exit12']), a, b)['bh']['total_return_pct']:>9.1f}"
        for a, b in segs))
    print("\n  (空段=该窗口无交易; 正值占比见下)")
    for name, kw in CANDS.items():
        p = params(kw)
        vals = [run(d, p, a, b)["metrics"]["total_return_pct"] for a, b in segs]
        pos_seg = sum(1 for v in vals if v > 0)
        print(f"  {name:<26} 正值段 {pos_seg}/{len(vals)}  中位 {np.median(vals):>6.1f}%")

    print("\n" + "=" * 100)
    print("5. 置换检验: 打乱日收益的顺序(破坏时序结构, 保留分布), 看超额是否来自结构")
    print("=" * 100)
    rng = np.random.default_rng(42)
    for name, kw in CANDS.items():
        if "trail_atr" in kw:
            continue
        p = params(kw)
        base = run(d, p)["metrics"]["total_return_pct"]
        hits = 0
        N = 300
        pos = target_position(d, p)[0].reindex(d.index).fillna(0).to_numpy(float)
        r = d["close"].pct_change().fillna(0).to_numpy(float)
        for _ in range(N):
            perm = rng.permutation(r)
            pr = pd.Series(perm, index=d.index)
            # 用同样的持仓轨迹作用在打乱后的收益上(检验"择时轨迹 vs 随机收益")
            eq = (1 + pr * np.r_[0, pos[:-1]]).cumprod()
            tot = (eq.iloc[-1] - 1) * 100
            if tot >= base:
                hits += 1
        print(f"  {name:<26} 原策略 {base:>7.1f}%  |  随机受益序列中跑赢的比例 {hits}/{N} = {hits/N:.1%}")
    print("\n  说明: 打乱的是收益序列的**时间顺序**, 保留持仓轨迹 —— 检验'在正确的时点在场'是否真的重要。")


if __name__ == "__main__":
    main()
