"""富瀚微(300613.SZ) 深回撤回归策略 — 自包含信号引擎

自包含(不依赖 fuhan_lib / reversion_strategy), 可直接被仓库回测框架调用:
    run_dir/config.json + run_dir/code/signal_engine.py
    python -m backtest.runner <run_dir>

策略结构(论证见 REPORT.md / 冻结规格见 STRATEGY.md):

    空仓 → 满仓 : dd_high20 < -22%           距 20 日最高价回撤超 22%(等"洗盘")
    满仓 → 空仓 : dist_ma20 > +11%           收盘回到 MA20 上方 11%(均值回归完成)
               或 收盘 < 入场价 × 0.92        单笔止损 8%

    不加趋势闸门 / 不加追踪止损 / 不加任何确认层 —— 三者均经实测为负贡献。

为什么是逆势而非顺势: 本标的在 5~20 日尺度上**均值回归**(dist_ma20 / dd_high60 / ret20 的
IC20 全为负且三期同号, |IC| 0.15~0.24), 与 301526(趋势延续)恰好相反 ——
把 301526 那套"买强势"的滞回带搬过来捕获率 -1.25(亏损)。

输出: Dict[str, pd.Series] — 目标仓位(0~1), t 日收盘生成, t+1 开盘成交。
"""
from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd


# 注: 写成函数而非模块级常量 —— 仓库回测框架的 AST 安全门只允许字面量赋值,
# 而"负数常量"在 AST 中是 UnaryOp, 会被判定为可执行语句。
def default_params() -> dict:
    return {
        "entry_thresh": -22.0,   # dd_high20 < 此值 → 建仓
        "exit_dist": 11.0,       # dist_ma20 > 此值 → 离场(回归达标)
        "stop_loss": 0.08,       # 自入场价回撤此比例 → 离场(单笔止损)
        "dd_window": 20,         # 回撤窗口(距 N 日最高价)
        "ma_window": 20,         # 回归基准均线
    }


def _data_dir() -> Path:
    here = Path(__file__).resolve().parent
    for cand in (here / "data", here.parent / "data", here.parent.parent / "data"):
        if (cand / "px_qfq.csv").exists():
            return cand
    return Path("data")


def build_features(df: pd.DataFrame | None = None, p: dict | None = None) -> pd.DataFrame:
    """因果特征。df 为 None 时从本地 CSV 读取。

    只用到两个特征 —— dd_high20 与 dist_ma20, 均可由收盘/最高价直接算得, 无外部数据依赖。
    """
    p = {**default_params(), **(p or {})}
    if df is None:
        px = pd.read_csv(_data_dir() / "px_qfq.csv", parse_dates=["date"])
        px = px.set_index("date").sort_index()
    else:
        px = df.copy()
        px.index = pd.to_datetime(px.index)
        px = px.sort_index()
    px = px[~px.index.duplicated(keep="last")]

    c, h = px["close"], px["high"]
    n_ma = p["ma_window"]
    px["ma20"] = c.rolling(n_ma).mean()
    px["dist_ma20"] = (c / px["ma20"] - 1) * 100
    px["dd_high20"] = (c / h.rolling(p["dd_window"]).max() - 1) * 100
    return px.replace([np.inf, -np.inf], np.nan)


def generate_target(df: pd.DataFrame, p: dict | None = None) -> pd.Series:
    """状态机 → 目标仓位序列(0~1)。"""
    p = {**default_params(), **(p or {})}
    c = df["close"].to_numpy(float)
    dd = df["dd_high20"].to_numpy(float)
    dm = df["dist_ma20"].to_numpy(float)
    out = np.zeros(len(df))
    in_pos = False
    entry_px = 0.0
    for i in range(len(df)):
        if in_pos:
            if c[i] <= entry_px * (1 - p["stop_loss"]):
                in_pos = False
                continue
            if np.isfinite(dm[i]) and dm[i] > p["exit_dist"]:
                in_pos = False
                continue
            out[i] = 1.0
        elif np.isfinite(dd[i]) and dd[i] < p["entry_thresh"]:
            in_pos, entry_px, out[i] = True, c[i], 1.0
    return pd.Series(out, index=df.index, name="target")


class SignalEngine:
    """仓库回测框架入口: generate(data_map) -> {code: target_weights}。"""

    def generate(self, data_map: dict) -> dict:
        code = next(iter(data_map))
        try:
            df = build_features()
        except Exception:            # 本地 CSV 不可用时退化为框架传入的数据
            raw = data_map[code].copy()
            raw.index = pd.to_datetime(raw.index)
            df = build_features(raw.sort_index())
        return {code: generate_target(df)}
