#!/usr/bin/env python3
"""富瀚微 300613.SZ 均值回归策略 —— "长期上升趋势中的超卖"。

设计依据(全部来自本目录 cond_structure.py / explore_signals.py 的实测):
  1. 本标的在 5~20 日尺度上**均值回归**, 不是趋势延续: dist_ma20 / dd_high60 / ret20 的
     IC20 全为负且三期同号(|IC| 0.15~0.24)。这与 301526(趋势延续)恰好相反 ——
     所以 301526 那套"买强势"的滞回带策略搬到本标的捕获率 -1.25(亏损)。
  2. 回归边缘**条件于长期趋势**: close>MA120 时, dist_ma20 最低分位 → 未来20日均值 +9.46%、
     胜率 60.3%; 最高分位 → -4.97%、胜率 23.6%。而 close<MA60 时同口径毫无梯度(噪声)。
  3. 完美前瞻上限(ZigZag 15% 逐段): 2025+2026 上行段复利 +830% vs 买入持有 +20.1%。

与 301526 策略的关键差别:
  * 入场是**逆势**(等回调), 不是突破; 出场是**回归目标或趋势破坏**, 不是跌破均线带。
  * 需要 MA120 长趋势闸门(301526 用 MA60); 因本标的 MA60 上下穿越过于频繁。
  * 加波动自适应带宽: 本标的 ATR% 中位 4.6%(301526 为 3% 量级), 固定百分比带宽会被反复打脸。
"""
from __future__ import annotations

import argparse
import json
from dataclasses import asdict, dataclass
from pathlib import Path

import numpy as np
import pandas as pd

import fuhan_lib as L
from swing_strategy import backtest          # 复用已认证的执行/成本引擎(创业板 20% 涨跌停)

LIMIT_PCT = 0.199


@dataclass
class RParams:
    # ── L1 长期趋势闸门: 只在长期上升趋势里做多 ──
    gate_ma: int = 120            # 趋势闸门均线
    gate_band: float = 0.0        # 允许收盘低于闸门均线的幅度(0 = 严格在均线上方)
    # ── L2 建仓: 趋势内的超卖 ──
    entry_mode: str = "dist"      # dist=距MA20跌幅 / dd=距20日高点回撤 / atr=ATR倍数
    entry_thresh: float = -8.0    # dist 模式: dist_ma20 < 此值; dd 模式: dd_high20 < 此值
    entry_atr_mult: float = 1.5   # atr 模式: dist_ma20 < -mult×ATR%
    # ── L3 出场 ──
    exit_dist: float = 8.0        # 回归目标: dist_ma20 > 此值 → 离场
    trail_atr: float = 0.0        # >0 启用追踪止损(自持仓最高价回撤 mult×ATR%); 0=关闭
    stop_loss: float = 0.0        # >0 启用单笔止损(自入场价下跌该比例离场); 0=关闭
    time_stop: int = 0            # >0 启用时间止损(持仓超过 N 自然日且仍亏损 → 离场)
    min_hold: int = 0             # >0 时建仓后 N 日内不允许离场(抑制抖动的日内进出)
    hard_stop: bool = True        # 收盘跌破趋势闸门 → 硬止损
    # ── L4 仓位 ──
    scale_by_atr: bool = False    # 按 ATR% 反比缩放仓位(波动大时减仓)
    atr_ref: float = 4.6          # 缩放基准 ATR%(本标的 ATR% 中位)
    max_pos: float = 1.0          # 仓位上限
    # ── 可选确认层 ──
    need_rz_inflow: bool = False  # 需融资余额占比 20 日变化 > 0


def build(d: pd.DataFrame) -> pd.DataFrame:
    d = L.add_features(d)
    for n in (100, 120, 150, 200, 250):
        if f"ma{n}" not in d.columns:
            d[f"ma{n}"] = d["close"].rolling(n).mean()
    return d


def target_position(d: pd.DataFrame, p: RParams) -> tuple[pd.Series, pd.Series]:
    """状态机 → (目标仓位, 原因)。T 日收盘决策, T+1 开盘成交。"""
    c = d["close"]
    # gate_ma=0 → 不加趋势闸门(只做超卖回归)
    ok_gate = (pd.Series(True, index=d.index) if p.gate_ma <= 0
               else c > d[f"ma{p.gate_ma}"] * (1 + p.gate_band))

    if p.entry_mode == "dist":
        entry = d["dist_ma20"] < p.entry_thresh
    elif p.entry_mode == "dd":
        entry = d["dd_high20"] < p.entry_thresh
    elif p.entry_mode == "atr":
        entry = d["dist_ma20"] < -p.entry_atr_mult * d["atr_pct"]
    else:
        raise ValueError(f"未知 entry_mode {p.entry_mode}")
    if p.need_rz_inflow:
        entry = entry & (d["rz_pct_float_chg20"] > 0).fillna(False)

    exit_reg = d["dist_ma20"] > p.exit_dist

    cn = c.to_numpy(float)
    gv = ok_gate.to_numpy(bool)
    ev = entry.fillna(False).to_numpy(bool)
    xv = exit_reg.fillna(False).to_numpy(bool)
    atr = d["atr_pct"].to_numpy(float)
    valid = ~np.isnan(atr)

    out = np.zeros(len(d))
    why = np.array([""] * len(d), dtype=object)
    in_pos, peak, entry_i = False, 0.0, -1
    idx = d.index
    for i in range(len(d)):
        if in_pos:
            peak = max(peak, cn[i])
            held = (idx[i] - idx[entry_i]).days
            if p.trail_atr > 0 and valid[i] and cn[i] <= peak * (1 - p.trail_atr * atr[i] / 100):
                in_pos = False
                why[i] = f"追踪止损({cn[i] / peak - 1:.1%})"
                continue
            if p.stop_loss > 0 and cn[i] <= cn[entry_i] * (1 - p.stop_loss):
                in_pos = False
                why[i] = f"单笔止损({cn[i] / cn[entry_i] - 1:.1%})"
                continue
            if p.time_stop > 0 and held >= p.time_stop and cn[i] < cn[entry_i]:
                in_pos = False
                why[i] = f"时间止损({held}天仍亏损)"
                continue
            if p.hard_stop and p.gate_ma > 0 and not gv[i]:
                in_pos = False
                why[i] = f"跌破MA{p.gate_ma}(硬止损)"
                continue
            if xv[i] and held >= p.min_hold:
                in_pos = False
                why[i] = f"回归达标(dist_ma20>{p.exit_dist:.0f}%)"
                continue
            w = 1.0
            if p.scale_by_atr and valid[i]:
                w = float(np.clip(p.atr_ref / atr[i], 0.3, 1.2))
            out[i], why[i] = min(w, p.max_pos), "持有"
        elif ev[i] and gv[i]:
            in_pos, peak, entry_i = True, cn[i], i
            w = 1.0
            if p.scale_by_atr and valid[i]:
                w = float(np.clip(p.atr_ref / atr[i], 0.3, 1.2))
            out[i], why[i] = min(w, p.max_pos), "超卖建仓"
        else:
            why[i] = ("趋势闸门外" if not gv[i] else
                      "等待超卖" if not ev[i] else "闸门外")
    return (pd.Series(out, index=d.index, name="target"),
            pd.Series(why, index=d.index, name="reason"))


def run(d: pd.DataFrame, p: RParams, start: str | None = None,
        end: str | None = None) -> dict:
    pos, why = target_position(d, p)
    sub = d if not (start or end) else d.loc[start:end]
    res = backtest(sub, pos.reindex(sub.index))
    bh = backtest(sub, pd.Series(1.0, index=sub.index))
    res["bh"] = bh["metrics"]
    res["pos"] = pos
    res["why"] = why
    res["window"] = (str(sub.index.min().date()), str(sub.index.max().date()), len(sub))
    return res


PRESETS: dict[str, dict] = {
    # ★ 冻结默认档: 平台中心(见 STRATEGY.md §2)。全样本 307.0% / 回撤 -16.2% / Calmar 3.03
    "balanced": {"entry_thresh": -22.0, "exit_dist": 11.0, "stop_loss": 0.08},
    # 收益最大档: 平台内收益最高格(exit 推到平台上沿)。全样本 325.8% / 回撤 -16.2%
    #   代价: exit 再往上 1 格(13)回撤就跳到 -28.9%, 缓冲比 balanced 少一格
    "max_return": {"entry_thresh": -22.0, "exit_dist": 12.0, "stop_loss": 0.08},
    # 削回撤档: 按 ATR 反比缩放仓位。全样本 213.9% / 回撤 -13.7%(收益让渡换回撤)
    "defensive": {"entry_thresh": -22.0, "exit_dist": 11.0, "stop_loss": 0.08,
                  "scale_by_atr": True},
}
# 平台(参数容差, STRATEGY.md §2 有完整表):
#   entry_thresh ∈ [-23, -22]  → 收益 +246%~+328%, 回撤 -16.2%
#   exit_dist    ∈ [9, 12]     → 同上;  ≥13 回撤跳到 -28.9%
#   stop_loss    ∈ [0.08, 0.10]→ 0.08 给 -16.2%, 0.10 给 -20.9%
# 平台外的悬崖(不要碰):
#   entry_thresh ≥ -21 → 回撤 -32.8%、收益掉到 +136%
#   exit_dist   ≥ 13   → 回撤 -28.9%
#   stop_loss   ≥ 0.12 → 回撤 -23.4%, 最差单笔 -21.7%
# 已实测**无效**的叠加层(不要加, 见 REPORT.md §7):
#   趋势闸门(MA60/120/250)、追踪止损(2.0~2.5×ATR)、融资余额占比过滤、
#   大盘同步超卖确认、时间止损(该配置下从不触发)
REGRESSION = 307.0      # 已知输入 → 已知输出(balanced, 全样本). 改动后必须先跑 --regress


def regress() -> None:
    """回归校验: 冻结配置在全样本上必须复现 307.0%。"""
    d = build(L.load_panel())
    got = run(d, RParams(entry_mode="dd", gate_ma=0, **PRESETS["balanced"]))["metrics"]["total_return_pct"]
    ok = abs(got - REGRESSION) < 0.1
    print(f"[regress] balanced 全样本收益 {got:.2f}%  期望 {REGRESSION:.1f}%  "
          f"{'OK' if ok else '*** 不一致 —— 先查改动 ***'}")
    m = run(d, RParams(entry_mode="dd", gate_ma=0, **PRESETS["max_return"]))["metrics"]
    print(f"[regress] max_return 全样本收益 {m['total_return_pct']:.2f}%  期望 325.8%  "
          f"{'OK' if abs(m['total_return_pct'] - 325.8) < 0.1 else '*** 不一致 ***'}")
    raise SystemExit(0 if ok else 1)


def main() -> None:
    ap = argparse.ArgumentParser(description="富瀚微深回撤回归策略")
    ap.add_argument("--preset", default="balanced", choices=list(PRESETS))
    ap.add_argument("--start", default=None)
    ap.add_argument("--end", default=None)
    ap.add_argument("--detail", action="store_true")
    ap.add_argument("--signal", action="store_true")
    ap.add_argument("--regress", action="store_true", help="回归校验")
    args = ap.parse_args()

    if args.regress:
        regress()

    d = build(L.load_panel())
    p = RParams(entry_mode="dd", gate_ma=0, **PRESETS[args.preset])
    res = run(d, p, args.start, args.end)
    if args.signal:
        pos, why = target_position(d, p)
        last = d.iloc[-1]
        print(json.dumps({"as_of": str(d.index[-1].date()),
                          "close": float(last["close"]),
                          "target": float(pos.iloc[-1]), "reason": str(why.iloc[-1]),
                          "entry_thresh(dd_high20<)": p.entry_thresh,
                          "exit_thresh(dist_ma20>)": p.exit_dist,
                          "stop_loss": p.stop_loss,
                          "dist_ma20": round(float(last["dist_ma20"]), 2),
                          "dd_high20": round(float(last["dd_high20"]), 2),
                          "dd_high60": round(float(last["dd_high60"]), 2),
                          "atr_pct": round(float(last["atr_pct"]), 2),
                          "signal_fire": bool(last["dd_high20"] < p.entry_thresh)},
                         ensure_ascii=False, indent=2))
        return
    a, b, n = res["window"]
    print(f"\n=== 富瀚微 | 预设 {args.preset} | {a}~{b} ({n} bars) ===")
    print(f"{'指标':<14}{'策略':>12}{'买入持有':>12}")
    for k, nm in (("total_return_pct", "总收益%"), ("cagr_pct", "年化%"),
                  ("max_drawdown_pct", "最大回撤%"), ("sharpe", "Sharpe"),
                  ("calmar", "Calmar"), ("n_trades", "交易数"),
                  ("win_rate_pct", "胜率%"), ("profit_factor", "盈亏比"),
                  ("avg_hold_days", "平均持仓天"), ("vol_annual_pct", "年化波动%")):
        print(f"{nm:<14}{res['metrics'][k]:>12.2f}{res['bh'][k]:>12.2f}")
    if args.detail:
        tr = pd.DataFrame(res["trades"])
        if len(tr):
            tr["entry"] = tr["entry"].dt.date
            tr["exit"] = tr["exit"].dt.date
            print(f"\n交易明细({len(tr)} 笔):")
            print(tr.round(2).to_string(index=False))


if __name__ == "__main__":
    main()
