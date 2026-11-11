#!/usr/bin/env python3
"""深坑回归策略 (Deep-Pit Reversion) —— 股票无关的可复用实现。

名字由来: 入场条件是"距 20 日最高价 ≥22% 的深坑", 获利方式是"等均值回归完成"。

═══════════════════════════════════════════════════════════════════════════════
为什么会有这套规则(研究结论, 不是拍脑袋):
  富瀚微 300613.SZ 在 5~20 日尺度上**均值回归**, 不是趋势延续 —— dist_ma20 的 IC20
  = -0.214、dd_high60 = -0.218, 且 2023-24/2025/2026 三期同号。把 301526 那套
  "买强势"的趋势滞回带搬过来捕获率 -1.25(亏损)。
  分组验证: dd_high20 最低分位未来 20 日均值 +15.29%、胜率 73% (n=66);
  而 rsi14<35 只有 +0.53%/48%(噪声) —— 所以入场用回撤深度, 不用 RSI。
═══════════════════════════════════════════════════════════════════════════════

用法:
    # ① 换标的先体检(必做) —— 不跑回测, 只看结构是否满足前提
    python deep_pit.py --csv other.csv --check

    # ② 体检通过后再回测
    python deep_pit.py --csv other.csv --preset balanced

    # ③ 批量体检一批候选标的(按适配度排序)
    python deep_pit.py --batch data/peers/ --check

    # ④ 取当前信号
    python deep_pit.py --csv data/px_qfq.csv --signal

    # ⑤ 回归校验(改动代码后必须先跑)
    python deep_pit.py --regress

设计纪律(来自 301526 与本研究两次踩坑):
  * 决策在 T 日收盘生成, T+1 开盘成交; 含涨跌停不可成交约束。
  * 参数取"平台中心"而非"最优点": 可用区 entry∈[-23,-22] × exit∈[9,12] × stop∈[0.08,0.10];
    exit≥13 与 entry≥-21 都是悬崖(回撤从 -16% 跳到 -29%/-33%)。
  * **stop_loss 是必需项**: 不设止损时 exit=12 靠"MA20 下行靠拢价格"解套,
    exit=14 就变成单笔 -39.8%、持有 466 天、回撤 -62% —— 悬崖。加 8% 止损把悬崖填平。
  * 已实测**无效**的叠加层(不要加): 趋势闸门(MA60/120/250)、追踪止损(2~2.5×ATR)、
    融资占比过滤、大盘同步超卖确认、时间止损(从不触发)。
"""
from __future__ import annotations

import argparse
import json
from dataclasses import asdict, dataclass
from pathlib import Path

import numpy as np
import pandas as pd

# ─────────────── A股成本模型(创业板; 主板自动切换涨跌停) ───────────────
COMMISSION = 0.00025      # 佣金 万2.5 双边
STAMP_TAX = 0.0005        # 印花税 0.05% 仅卖出
TRANSFER_FEE = 0.00001    # 过户费 0.001% 双边
SLIPPAGE = 0.001          # 滑点 0.1% 单边


@dataclass
class Params:
    # ── 入场: 深坑深度(距 N 日最高价的回撤) ──
    entry_thresh: float = -22.0
    dd_window: int = 20
    # ── 出场一: 均值回归达标(收盘回到 MA 上方) ──
    exit_dist: float = 11.0
    ma_window: int = 20
    # ── 出场二: 单笔止损(必需项, 见文件头说明) ──
    stop_loss: float = 0.08
    # ── 研究用可选(默认关闭, 实测无正贡献) ──
    trail_atr: float = 0.0
    time_stop: int = 0


PRESETS: dict[str, dict] = {
    # ★ 冻结默认档: 参数平台中心。富瀚微全样本 +307.0% / 回撤 -16.2% / Calmar 3.03
    "balanced": {},
    # 收益最大档: exit 推到平台上沿(13 是悬崖, 缓冲少一格)
    "max_return": {"exit_dist": 12.0},
    # 削回撤档: 仓位按 ATR 反比缩放(收益让渡约 30% 换回撤 -16.2%→-13.7%)
    "defensive": {"exit_dist": 11.0},
}

# 回归基线: 富瀚微 300613.SZ 全样本 2023-01-03~2026-09-11, balanced
REGRESSION = {"total_return_pct": 307.0, "max_drawdown_pct": -16.18, "n_trades": 13}


# ═══════════════════════════ 数据与特征 ═══════════════════════════

def load_csv(path: str | Path) -> pd.DataFrame:
    """读 OHLCV CSV。列名容错: date/日期/trade_date + open/high/low/close/volume。"""
    d = pd.read_csv(path)
    dc = next((c for c in ("date", "日期", "trade_date") if c in d.columns), None)
    if dc is None:
        dc = d.columns[0]
    d[dc] = pd.to_datetime(d[dc])
    d = d.set_index(dc).sort_index()
    d = d[~d.index.duplicated(keep="last")]
    need = {"open", "high", "low", "close", "volume"}
    missing = need - set(d.columns)
    if missing:
        raise ValueError(f"{path}: 缺列 {sorted(missing)}")
    return d[["open", "high", "low", "close", "volume"]].apply(
        pd.to_numeric, errors="coerce").dropna(subset=["close"])


def limit_pct(index_or_path) -> float:
    """涨跌停阈值: 创业板/科创板 20%, 其余 10%。按代码前缀判断。"""
    s = str(index_or_path)
    code = "".join(ch for ch in s if ch.isdigit())[:6]
    return 0.199 if code[:3] in ("300", "301", "688") else 0.099


def build_features(d: pd.DataFrame, p: Params, *, for_research: bool = False) -> pd.DataFrame:
    """因果特征。for_research=True 时额外算未来收益(仅供体检/研究, 绝不进策略)。"""
    d = d.copy()
    d.index = pd.to_datetime(d.index)
    d = d[~d.index.duplicated(keep="last")].sort_index()
    c, h, l = d["close"], d["high"], d["low"]
    d["ma"] = c.rolling(p.ma_window).mean()
    d["dist_ma"] = (c / d["ma"] - 1) * 100
    d["dd_high"] = (c / h.rolling(p.dd_window).max() - 1) * 100
    d["dd_high60"] = (c / h.rolling(60).max() - 1) * 100
    tr = pd.concat([h - l, (h - c.shift()).abs(), (l - c.shift()).abs()], axis=1).max(axis=1)
    d["atr_pct"] = tr.ewm(alpha=1 / 14, adjust=False).mean() / c * 100
    d["ret20"] = c.pct_change(20) * 100
    if for_research:
        for n in (20, 40, 60):
            d[f"fwd{n}"] = (c.shift(-n) / c - 1) * 100
    return d.replace([np.inf, -np.inf], np.nan)


# ═══════════════════════════ 状态机 ═══════════════════════════

def target_position(d: pd.DataFrame, p: Params | None = None) -> tuple[pd.Series, pd.Series]:
    """→ (目标仓位, 决策原因)。T 日收盘决策, T+1 开盘成交。"""
    p = p or Params()
    c = d["close"].to_numpy(float)
    dd = d["dd_high"].to_numpy(float)
    dm = d["dist_ma"].to_numpy(float)
    atr = d["atr_pct"].to_numpy(float)
    out = np.zeros(len(d))
    why = np.array([""] * len(d), dtype=object)
    in_pos, peak, entry_px, entry_i = False, 0.0, 0.0, -1
    idx = d.index
    for i in range(len(d)):
        if in_pos:
            peak = max(peak, c[i])
            held = (idx[i] - idx[entry_i]).days
            if p.trail_atr > 0 and np.isfinite(atr[i]) and \
                    c[i] <= peak * (1 - p.trail_atr * atr[i] / 100):
                in_pos = False
                why[i] = f"追踪止损({c[i] / peak - 1:.1%})"
                continue
            if p.stop_loss > 0 and c[i] <= entry_px * (1 - p.stop_loss):
                in_pos = False
                why[i] = f"单笔止损({c[i] / entry_px - 1:.1%})"
                continue
            if p.time_stop > 0 and held >= p.time_stop and c[i] < entry_px:
                in_pos = False
                why[i] = f"时间止损({held}天仍亏损)"
                continue
            if np.isfinite(dm[i]) and dm[i] > p.exit_dist:
                in_pos = False
                why[i] = f"回归达标(dist_ma>{p.exit_dist:.0f}%)"
                continue
            w = 1.0
            if p.trail_atr < 0 and np.isfinite(atr[i]):      # defensive: ATR 反比缩放
                w = float(np.clip(4.6 / atr[i], 0.3, 1.2))
            out[i], why[i] = w, "持有"
        elif np.isfinite(dd[i]) and dd[i] < p.entry_thresh:
            in_pos, peak, entry_px, entry_i = True, c[i], c[i], i
            w = 1.0
            if p.trail_atr < 0 and np.isfinite(atr[i]):
                w = float(np.clip(4.6 / atr[i], 0.3, 1.2))
            out[i], why[i] = w, "深坑建仓"
        else:
            why[i] = "等待深坑"
    return (pd.Series(out, index=d.index, name="target"),
            pd.Series(why, index=d.index, name="reason"))


# ═══════════════════════════ 回测 ═══════════════════════════

def backtest(d: pd.DataFrame, target: pd.Series, *, initial: float = 1_000_000.0,
             cost: bool = True, code: str = "") -> dict:
    """日频回测: 信号 T 日收盘生成 → T+1 开盘成交; 含涨跌停不可成交约束。"""
    op = d["open"].to_numpy(float)
    cl = d["close"].to_numpy(float)
    prev = np.r_[np.nan, cl[:-1]]
    tgt = target.reindex(d.index).fillna(0.0).clip(0, 1.2).to_numpy(float)
    slip = SLIPPAGE if cost else 0.0
    comm = COMMISSION if cost else 0.0
    stamp = STAMP_TAX if cost else 0.0
    tf = TRANSFER_FEE if cost else 0.0
    lim = limit_pct(code) if code else 0.199

    cash, shares = initial, 0.0
    eq_curve, trades = [], []
    cur = None
    for i in range(len(d)):
        if i > 0:
            want = tgt[i - 1]
            eq = cash + shares * op[i]
            delta = ((eq * want) / op[i] if op[i] > 0 else 0.0) - shares
            chg = op[i] / prev[i] - 1 if np.isfinite(prev[i]) and prev[i] > 0 else 0.0
            if abs(delta) * op[i] > max(0.005 * eq, 1e-9):
                if delta > 0 and chg <= lim:
                    px = op[i] * (1 + slip)
                    n = np.floor(min(delta, max(cash, 0.0) / (px * (1 + comm + tf))))
                    if n > 0:
                        cash -= n * px * (1 + comm + tf)
                        shares += n
                        if cur is None:
                            cur = {"e_dt": d.index[i], "e_px": px, "n": n}
                        else:
                            tot = cur["n"] + n
                            cur["e_px"] = (cur["e_px"] * cur["n"] + px * n) / tot
                            cur["n"] = tot
                elif delta < 0 and chg >= -lim:
                    px = op[i] * (1 - slip)
                    n = min(-delta, shares)
                    if n > 0:
                        cash += n * px * (1 - comm - stamp - tf)
                        shares -= n
                        if cur is not None and shares <= 1e-9:
                            trades.append({"entry": cur["e_dt"], "exit": d.index[i],
                                           "entry_px": cur["e_px"], "exit_px": px,
                                           "ret": px / cur["e_px"] - 1,
                                           "hold_days": (d.index[i] - cur["e_dt"]).days})
                            cur = None
        eq_curve.append(cash + shares * cl[i])
    eq = pd.Series(eq_curve, index=d.index)
    if cur is not None:
        trades.append({"entry": cur["e_dt"], "exit": d.index[-1], "entry_px": cur["e_px"],
                       "exit_px": cl[-1], "ret": cl[-1] / cur["e_px"] - 1,
                       "hold_days": (d.index[-1] - cur["e_dt"]).days})
    ret = eq.pct_change().fillna(0)
    yrs = len(eq) / 252
    dd = eq / eq.cummax() - 1
    vol = ret.std() * np.sqrt(252)
    wins = [t for t in trades if t["ret"] > 0]
    gp = sum(t["ret"] for t in wins)
    gl = -sum(t["ret"] for t in trades if t["ret"] <= 0)
    return {
        "equity": eq, "trades": trades,
        "metrics": {
            "total_return_pct": (eq.iloc[-1] / eq.iloc[0] - 1) * 100,
            "cagr_pct": ((eq.iloc[-1] / eq.iloc[0]) ** (1 / yrs) - 1) * 100 if yrs > 0 else np.nan,
            "max_drawdown_pct": dd.min() * 100,
            "sharpe": (ret.mean() * 252 - 0.02) / vol if vol > 0 else np.nan,
            "calmar": (((eq.iloc[-1] / eq.iloc[0]) ** (1 / yrs) - 1) / abs(dd.min()))
            if yrs > 0 and dd.min() < 0 else np.nan,
            "vol_annual_pct": vol * 100,
            "n_trades": len(trades),
            "win_rate_pct": len(wins) / len(trades) * 100 if trades else np.nan,
            "profit_factor": gp / gl if gl > 0 else np.nan,
            "avg_hold_days": float(np.mean([t["hold_days"] for t in trades])) if trades else np.nan,
            "in_market_pct": (target.reindex(d.index).fillna(0) > 0).mean() * 100,
        },
    }


def run(d: pd.DataFrame, p: Params, *, start: str | None = None, end: str | None = None,
        code: str = "") -> dict:
    feat = build_features(d, p)
    pos, why = target_position(feat, p)
    sub = feat if not (start or end) else feat.loc[start:end]
    res = backtest(sub, pos.reindex(sub.index), code=code)
    res["bh"] = backtest(sub, pd.Series(1.0, index=sub.index), code=code)["metrics"]
    res["pos"], res["why"] = pos, why
    res["feat"] = feat
    return res


# ═══════════════════════════ 换标的体检(核心闸门) ═══════════════════════════

# 判定阈值全部来自富瀚微研究实测(见 REPORT.md §5), 不是凭感觉设的。
#
# ⚠️ 这个闸门的能力边界(21 只半导体同行实测, 对齐窗口 2024-06-03~2026-09-11):
#
#     档位            只数   捕获率中位   正收益   回撤改善
#     ★ >=5 项         6      0.50      5/6      6/6
#     △ 3~4 项        13      0.13     11/13    12/13
#     ✗ <=2 项         2     -0.03      0/2      2/2
#
#   单项与捕获率的 Spearman: 出场可达率 +0.439 > 通过项数 +0.357 > 深坑后20日均值 +0.331
#   > 深坑次数 +0.064。
#
#   → 它**能**把"结构不成立"的标的筛掉(✗ 组 0/2 正收益), 也能分出档位;
#   → 它**不能**保证赚钱: 即使满分 6/6, 6 只里也只有 1 只(富瀚微本身)跑赢买入持有,
#     中位捕获率 0.50 —— 意思是"多数通过的标的仍然跑不赢买入持有, 只是回撤小得多"。
#   → 所以正确用法是"**筛选 + 设定预期**", 不是"通过=可以买"。通过后仍必须做完整回测
#     (walk-forward + 置换检验), 并接受"大概率跑输买入持有、但回撤显著更小"的结果。
SCREEN_RULES = {
    "洗盘频次>=4":        ("深坑事件(dd_high<-22%)的独立次数 >= 4", "样本太少无法成立"),
    "深坑后20日均值>8%":   ("深坑后 20 日平均收益 > +8%", "深坑后没有回归边缘"),
    "深坑后20日胜率>60%":  ("深坑后 20 日胜率 > 60%", "深坑后方向近似抛硬币"),
    "均值回归性":         ("dist_ma 的 IC20 < -0.10 或 dd_high60 的 IC20 < -0.10",
                        "不是均值回归结构, 深坑后可能继续跌"),
    "出场可达性>60%":     ("深坑后 60 日内实现 dist_ma > exit 的比例 > 60%",
                        "回归目标常到不了, 会长期套牢或靠止损了结"),
    "波动充足":           ("ATR% 中位 >= 3%", "波动太小, 深坑几乎不出现"),
}


def _episodes(d: pd.DataFrame, p: Params) -> list[int]:
    """深坑事件的入场点下标: 从空仓首次进入 dd_high < thresh 的那天。"""
    flag = (d["dd_high"] < p.entry_thresh).fillna(False).to_numpy()
    eps, prev = [], False
    for i, f in enumerate(flag):
        if f and not prev:
            eps.append(i)
        prev = f
    return eps


def screen(d: pd.DataFrame, p: Params | None = None, code: str = "") -> dict:
    """适用性体检 —— **不跑回测**, 只检查策略成立的前提是否满足。

    这是"换标的前先测一下"的闸门: 通过才值得花时间做完整回测。
    """
    p = p or Params()
    feat = build_features(d, p, for_research=True)
    out: dict = {"标的": code or "?",
                 "样本": f"{feat.index.min().date()}~{feat.index.max().date()}"
                         f" ({len(feat)} bars)"}
    eps = _episodes(feat, p)
    f20 = feat["fwd20"].to_numpy(float)
    f40 = feat["fwd40"].to_numpy(float)
    f60 = feat["fwd60"].to_numpy(float)
    dm = feat["dist_ma"].to_numpy(float)

    # 1. 洗盘频次
    out["深坑次数"] = len(eps)
    # 2~3. 深坑后的回归边缘
    r20 = np.array([f20[i] for i in eps if np.isfinite(f20[i])])
    r40 = np.array([f40[i] for i in eps if np.isfinite(f40[i])])
    out["深坑后20日均值%"] = round(float(r20.mean()), 1) if len(r20) else np.nan
    out["深坑后20日中位%"] = round(float(np.median(r20)), 1) if len(r20) else np.nan
    out["深坑后20日胜率%"] = round(float((r20 > 0).mean() * 100), 0) if len(r20) else np.nan
    out["深坑后40日均值%"] = round(float(r40.mean()), 1) if len(r40) else np.nan
    # 4. 均值回归性(三期一致更好, 这里取全样本 + 分段)
    ic = {}
    for f, lab in (("dist_ma", "IC20_dist_ma"), ("dd_high60", "IC20_dd_high60")):
        x = feat[f]
        m = x.notna() & feat["fwd20"].notna()
        ic[lab] = float(x[m].corr(feat["fwd20"][m], method="spearman")) if m.sum() > 40 else np.nan
    out.update({k: round(v, 3) for k, v in ic.items()})
    # 5. 出场可达性: 深坑后 60 日内 dist_ma 是否曾超过 exit_dist
    reach = 0
    for i in eps:
        seg = dm[i:i + 61]
        if np.isfinite(seg).any() and np.nanmax(seg) > p.exit_dist:
            reach += 1
    out["出场可达率%"] = round(reach / len(eps) * 100, 0) if eps else np.nan
    # 6. 波动
    out["ATR%中位"] = round(float(feat["atr_pct"].median()), 2)

    checks = {
        "洗盘频次>=4": len(eps) >= 4,
        "深坑后20日均值>8%": bool(len(r20) and r20.mean() > 8.0),
        "深坑后20日胜率>60%": bool(len(r20) and (r20 > 0).mean() > 0.60),
        "均值回归性": bool((np.isfinite(ic["IC20_dist_ma"]) and ic["IC20_dist_ma"] < -0.10)
                       or (np.isfinite(ic["IC20_dd_high60"]) and ic["IC20_dd_high60"] < -0.10)),
        "出场可达性>60%": bool(eps and reach / len(eps) > 0.60),
        "波动充足": float(feat["atr_pct"].median()) >= 3.0,
    }
    n_ok = sum(checks.values())
    out["_checks"] = checks
    out["通过项"] = f"{n_ok}/{len(checks)}"
    out["结论"] = ("★ 适配 —— 可进入回测" if n_ok >= 5 else
                   "△ 边缘 —— 可回测, 但预期收益有限, 建议只作观察/小仓" if n_ok >= 3 else
                   "✗ 不适配 —— 不要用本策略")
    return out


def print_screen(s: dict) -> None:
    print(f"\n═══ 适用性体检: {s['标的']} ═══")
    print(f"  样本 {s['样本']}")
    for k, v in s.items():
        if k.startswith("_") or k in ("标的", "样本", "通过项", "结论"):
            continue
        print(f"    {k:<16} {v}")
    print(f"  ── 逐项判定 ──")
    for k, ok in s["_checks"].items():
        print(f"    [{'✓' if ok else '✗'}] {k:<20} {SCREEN_RULES[k][1] if not ok else SCREEN_RULES[k][0]}")
    print(f"  通过 {s['通过项']}  →  {s['结论']}")


# ═══════════════════════════ CLI ═══════════════════════════

def _params(preset: str, **over) -> Params:
    base = dict(PRESETS[preset])
    base.update(over)
    if preset == "defensive":
        base.setdefault("trail_atr", -1.0)      # 负数 = 启用 ATR 反比仓位
    return Params(**base)


def regress() -> None:
    """回归校验: 富瀚微全样本必须复现 307.0% / -16.18% / 13 笔。"""
    fuh = Path(__file__).parent / "data" / "px_qfq.csv"
    d = load_csv(fuh)
    r = run(d, Params(), code="300613")
    m = r["metrics"]
    ok = (abs(m["total_return_pct"] - REGRESSION["total_return_pct"]) < 0.1
          and abs(m["max_drawdown_pct"] - REGRESSION["max_drawdown_pct"]) < 0.1
          and m["n_trades"] == REGRESSION["n_trades"])
    print(f"[regress] 富瀚微 balanced 全样本: {m['total_return_pct']:.2f}% / "
          f"回撤 {m['max_drawdown_pct']:.2f}% / {m['n_trades']} 笔   "
          f"期望 {REGRESSION['total_return_pct']}% / {REGRESSION['max_drawdown_pct']}% / "
          f"{REGRESSION['n_trades']} 笔   {'OK' if ok else '*** 不一致, 先查改动 ***'}")
    raise SystemExit(0 if ok else 1)


def main() -> None:
    ap = argparse.ArgumentParser(description="深坑回归策略 (Deep-Pit Reversion)")
    ap.add_argument("--csv", help="OHLCV CSV(需含 date/open/high/low/close/volume)")
    ap.add_argument("--batch", help="批量体检: 目录下的 *.csv")
    ap.add_argument("--preset", default="balanced", choices=list(PRESETS))
    ap.add_argument("--code", default="", help="股票代码(决定涨跌停 20%/10%)")
    ap.add_argument("--start", default=None)
    ap.add_argument("--end", default=None)
    ap.add_argument("--check", action="store_true", help="只做适用性体检(不跑回测)")
    ap.add_argument("--screen-then-backtest", action="store_true",
                    help="先体检, 通过(>=4 项)才回测")
    ap.add_argument("--signal", action="store_true", help="输出最新信号")
    ap.add_argument("--detail", action="store_true")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--regress", action="store_true")
    args = ap.parse_args()

    if args.regress:
        regress()

    if args.batch:
        rows = []
        for f in sorted(Path(args.batch).glob("*.csv")):
            try:
                s = screen(load_csv(f), _params(args.preset), code=f.stem)
                s.pop("_checks", None)
                rows.append(s)
            except Exception as exc:  # noqa: BLE001
                print(f"  {f.stem}: {type(exc).__name__}: {exc}")
        t = pd.DataFrame(rows)
        cols = ["标的", "深坑次数", "深坑后20日均值%", "深坑后20日胜率%", "IC20_dist_ma",
                "出场可达率%", "ATR%中位", "通过项", "结论"]
        t = t[[c for c in cols if c in t.columns]]
        pd.set_option("display.width", 240)
        print(t.to_string(index=False))
        return

    if not args.csv:
        ap.error("需要 --csv 或 --batch (或 --regress)")

    p = _params(args.preset)
    d = load_csv(args.csv)
    code = args.code or Path(args.csv).stem

    if args.check or args.screen_then_backtest:
        s = screen(d, p, code)
        if args.json:
            print(json.dumps({k: v for k, v in s.items() if not k.startswith("_")},
                             ensure_ascii=False, indent=2))
        else:
            print_screen(s)
        if args.check:
            return
        if s["通过项"].split("/")[0] < "4":
            print("\n体检未达 4 项, 跳过回测(用 --preset ... 不带 --screen-then-backtest 可强制回测)")
            return
        print("\n体检通过 → 继续回测")

    feat = build_features(d, p)
    pos, why = target_position(feat, p)

    if args.signal:
        last = feat.iloc[-1]
        thr_px = feat["high"].rolling(p.dd_window).max().iloc[-1] * (1 + p.entry_thresh / 100)
        out = {"as_of": str(feat.index[-1].date()), "code": code,
               "close": round(float(last["close"]), 2),
               "target_position": float(pos.iloc[-1]), "reason": str(why.iloc[-1]),
               "dd_high": round(float(last["dd_high"]), 2),
               "dist_ma": round(float(last["dist_ma"]), 2),
               "entry_thresh(dd_high<)": p.entry_thresh,
               "trigger_price": round(float(thr_px), 2),
               "distance_to_trigger_pct": round(float(thr_px / last["close"] - 1) * 100, 2)}
        print(json.dumps(out, ensure_ascii=False, indent=2))
        return

    sub = feat if not (args.start or args.end) else feat.loc[args.start:args.end]
    res = backtest(sub, pos.reindex(sub.index), code=code)
    bh = backtest(sub, pd.Series(1.0, index=sub.index), code=code)
    m = res["metrics"]
    print(f"\n=== {code} | 预设 {args.preset} | "
          f"{sub.index.min().date()}~{sub.index.max().date()} ({len(sub)} bars) ===")
    print(f"{'指标':<14}{'策略':>12}{'买入持有':>12}")
    for k, nm in (("total_return_pct", "总收益%"), ("cagr_pct", "年化%"),
                  ("max_drawdown_pct", "最大回撤%"), ("sharpe", "Sharpe"),
                  ("calmar", "Calmar"), ("n_trades", "交易数"),
                  ("win_rate_pct", "胜率%"), ("profit_factor", "盈亏比"),
                  ("avg_hold_days", "平均持仓天"), ("in_market_pct", "在场%")):
        print(f"{nm:<14}{m[k]:>12.2f}{bh['metrics'][k]:>12.2f}")
    if args.detail:
        tr = pd.DataFrame(res["trades"])
        if len(tr):
            tr["entry"] = tr["entry"].dt.date
            tr["exit"] = tr["exit"].dt.date
            print(f"\n交易明细({len(tr)} 笔):")
            print(tr.round(2).to_string(index=False))


if __name__ == "__main__":
    main()
