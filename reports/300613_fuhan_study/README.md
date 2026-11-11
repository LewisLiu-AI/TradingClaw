# 深坑回归策略（Deep-Pit Reversion）— 300613 富瀚微研究

> **策略名：深坑回归（Deep-Pit Reversion）** —— 入场是"距 20 日最高价 ≥22% 的深坑"，
> 获利方式是"等均值回归完成"。
>
> **结论请看 [REPORT.md](REPORT.md)**；可实盘的冻结规则见 **[STRATEGY.md](STRATEGY.md)**；
> **股票无关的实现见 `deep_pit.py`；使用说明见用户技能 `deep-pit-reversion`**。
> 数据采集与校验流程沿用 skill `ashare-data-lab`。

## 一句话结论

富瀚微是"剧烈震荡 + 深洗盘"结构的股票：**趋势跟随必然亏钱、深回撤抄底有效**。

买入持有 2023-01 至今只有 **+33.0%** 却承受 **-68.8%** 回撤；2025-2026 更是只有
**+19.3% / 回撤 -45.7%**。本研究的规则在同一窗口取得 **+133.5% / 回撤 -16.2%**，
全样本 **+307.0% / 回撤 -16.2% / Sharpe 1.44 / Calmar 3.03 / 13 笔 / 在场仅 24.7%**。

**把 301526 研究那套已冻结的趋势滞回带策略原样搬过来是失败的**：捕获率 **-1.25**
（策略 -41.3% vs 买入持有 +33.0%，62 笔、平均持仓 7 天）。原因是本标的在 5~20 日尺度上
**均值回归**（`dist_ma20` IC20 = -0.214、`dd_high60` = -0.218，三期同号），
与 301526 的趋势延续特性**方向相反**。

## 冻结的规则（`deep_pit.py --preset balanced`）

```
空仓 → 满仓 : 距 20 日最高价回撤 < -22%      (dd_high20 < -22)
满仓 → 空仓 : 收盘回到 MA20 上方 11%        (dist_ma20 > +11)
           或 收盘较入场价下跌 8%          (单笔止损)
```

刻意**不加**任何东西：无趋势闸门、无追踪止损、无确认层 —— 三者均经实测为负贡献。

## 快速开始

```bash
PY=/Users/lewis/code/TradingClaw/.venv/bin/python
cd /Users/lewis/code/TradingClaw/reports/300613_fuhan_study

# 回归校验(必须先过): 期望 307.02% / 回撤 -16.18% / 13 笔
$PY deep_pit.py --regress

# 换标的: 先体检, 通过再回测
$PY deep_pit.py --csv <目标.csv> --code <代码> --check
$PY deep_pit.py --csv <目标.csv> --code <代码> --screen-then-backtest --detail

# 批量体检候选标的
$PY deep_pit.py --batch data/peers_check/ --check

# 富瀚微回测 / 取信号
$PY deep_pit.py --csv data/px_qfq.csv --code 300613 --preset balanced --detail
$PY deep_pit.py --csv data/px_qfq.csv --code 300613 --signal

# 研究版(含实验档, 仅富瀚微)
$PY reversion_strategy.py --regress

# 回测(三档预设: balanced 默认 / max_return / defensive)
$PY reversion_strategy.py --preset balanced --detail

# 当前信号
$PY reversion_strategy.py --signal

# 换标的先体检(本规则是为富瀚微定制的, 不可直接移植)
$PY portability.py

# 走仓库回测框架
cd ../agent && VIBE_TRADING_ALLOWED_RUN_ROOTS=<repo>/reports \
  <repo>/.venv/bin/python -m backtest.runner <repo>/reports/300613_fuhan_study/run
# 交叉校验锚点: trade_count=13, win_rate=0.7692, max_drawdown=-0.1608
```

## 关键数字

| 指标 | 策略 `balanced` | 买入持有 |
|---|---|---|
| 全样本 2023-01~2026-09 | **+307.0%** | +33.0% |
| 最大回撤 | **-16.2%** | -68.8% |
| Sharpe / Calmar | 1.44 / 3.03 | 0.38 / 0.12 |
| **2025-2026（用户关注窗口）** | **+133.5% / 回撤 -16.2%** | +19.3% / -45.7% |
| 分年 | 2023 +1.7% / 2024 +71.4% / 2025 **+47.3%** / 2026YTD +58.5% | -16.3% / +41.0% / **-18.1%** / +41.1% |

**稳健性**：独立第二实现交叉验证完全一致；walk-forward 8 个半年段 **7 段为正**（买入持有 3/8）；
置换检验 p≈0.003；3 倍成本仍 +280.5%；参数可用区 16 格（`entry∈[-23,-22]` × `exit∈[9,12]` × `stop∈[0.08,0.10]`）。

**局限**：13 笔 / 3.4 年样本薄；跨 22 只同类标的捕获率中位仅 **0.17**（但回撤改善 21/22）
—— **削回撤能泛化、提收益不能**。详见 REPORT.md §9。

## 文件

| 文件 | 作用 |
|---|---|
| **`STRATEGY.md`** | **冻结规格书**：规则、三档预设、参数平台与悬崖、三条"不要做"、适用性体检 |
| **`REPORT.md`** | 完整研究报告：数据清单、标的画像、基本面与事件脉络、否证、信号研究、回测、稳健性、泛化性、风险 |
| **`deep_pit.py`** | **策略本体（股票无关）**：体检闸门 `--check` / 批量 `--batch` / 信号 `--signal` / 回测 / `--regress` |
| `reversion_strategy.py` | 富瀚微专用研究版（含 ATR 缩放等实验档；生产用 `deep_pit.py`） |
| `results_screen_vs_backtest.csv` | 体检闸门有效性实证（21 只标的：★档捕获率中位 0.50 vs ✗档 -0.03） |
| `signal_engine.py` | 自包含信号引擎（供仓库回测框架调用） |
| `fuhan_lib.py` | 数据汇聚（列名映射）+ 因果特征 + ZigZag 真值 |
| `swing_strategy.py` / `swing_lib.py` | 从 301526 研究复用的已认证执行/成本引擎（基线对照用） |
| `fetch_extra.py` | 补充数据：资金流（新浪兜底）/股东户数/龙虎榜/机构持股/业绩预告/分红/解禁 |
| `fetch_index.py` | 指数采集（skill 的 `fetch_index` 无兜底源，代理拦截时整段为空，故补新浪路径） |
| `normalize_extra.py` | 统一列名与文件名为 skill 约定的落盘规范 |
| `explore_signals.py` | 特征 IC 与三期稳定性 → `results_ic.csv` |
| `cond_structure.py` | 条件结构：趋势状态 × 超卖程度 |
| `bottom_profile.py` | ZigZag 波段底部画像 + 条件覆盖/边缘检验 |
| `grid_search.py` / `risk_grid.py` / `exit_robust.py` | 参数网格 / 尾部风控 / 出场边界（悬崖 vs 平台） |
| `validate_strategy.py` | 独立实现交叉验证 + walk-forward + 置换检验 + 成本敏感性 |
| `portability.py` | 跨 22 只标的泛化性 → `results_portability.csv` |
| `run/` | 仓库回测框架入口（`config.json` + `code/signal_engine.py`，含 run_card） |
| `data/` `data/events/` | 全部原始数据 CSV（含 `_manifest.json`） |
| `results_*.csv` | 全部结果产物 |

## 环境对照（开发 / 生产）

| | 开发机（macOS） | 生产服务器（47.100.42.183） |
|---|---|---|
| 本目录 | `/Users/lewis/code/TradingClaw/reports/300613_fuhan_study` | `/opt/vibe-trading/reports/300613_fuhan_study` |
| Python | `/Users/lewis/code/TradingClaw/.venv/bin/python` (3.12) | `/opt/vibe-trading/venv/bin/python` |
| 同步 | — | `scripts/sync_study.sh`（研究报告到生产的显式通道） |

## 数据源注意事项（本机特有）

东财 `push2his.eastmoney.com` / `push2.eastmoney.com` 被本机代理**整段拦截**（ProxyError），
因此：行情走新浪兜底、资金流走新浪 `MoneyFlow` 接口、指数走自建兜底。
`datacenter-web.eastmoney.com`（RPT_* 报表）可正常访问。数据已做跨源复核（0 处不符）。
