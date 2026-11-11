#!/usr/bin/env python3
"""把补充数据整理成 ashare-data-lab 的落盘约定: 英文列名 + `date` 索引 + 规范文件名。

- 规范文件名让校验器的低频白名单(LOW_FREQ)生效, 事件类文件才不会被误报缺口。
- 主日期列统一改名为 `date`, 校验器只认这个名字。
"""
from __future__ import annotations

from pathlib import Path

import pandas as pd

DATA = Path(__file__).parent / "data"

# 现有文件 → (规范文件名, 主日期列名)
RENAME = {
    "holder_num.csv": ("holders.csv", "END_DATE"),
    "dragon_tiger.csv": ("lhb.csv", "TRADE_DATE"),
    "inst_hold.csv": ("inst_participation.csv", "REPORT_DATE"),
    "dividend.csv": ("dividend.csv", "REPORT_DATE"),
    "forecast.csv": ("forecast.csv", "REPORT_DATE"),
    "holder_change.csv": ("holder_change.csv", "NOTICE_DATE"),
    "dt_seats_buy.csv": ("dt_seats_buy.csv", "TRADE_DATE"),
    "dt_seats_sell.csv": ("dt_seats_sell.csv", "TRADE_DATE"),
    "lockup.csv": ("lockup.csv", "FREE_DATE"),
}
SECONDARY_DATES = ("ANN_DATE", "HOLD_NOTICE_DATE", "NOTICE_DATE", "FREE_DATE",
                   "REPORT_DATE", "TRADE_DATE", "END_DATE", "UPDATE_DATE")


def norm(path: Path, date_col: str) -> pd.DataFrame | None:
    df = pd.read_csv(path)
    if date_col not in df.columns:
        # 兜底: 找第一个能整体解析成日期的列
        for c in df.columns:
            conv = pd.to_datetime(df[c], errors="coerce")
            if conv.notna().mean() > 0.9:
                date_col = c
                break
        else:
            print(f"  {path.name}: 找不到可解析的日期列, 跳过")
            return None
    df["date"] = pd.to_datetime(df[date_col], errors="coerce")
    df = df.dropna(subset=["date"]).sort_values("date")
    # 把其余日期列也解析为日期字符串(便于阅读), 但不作为索引
    for c in SECONDARY_DATES:
        if c in df.columns and c != date_col:
            df[c] = pd.to_datetime(df[c], errors="coerce").dt.date
    df = df.drop(columns=[date_col]).reset_index(drop=True)
    return df


def main() -> None:
    for src, (dst, dcol) in RENAME.items():
        p = DATA / src
        if not p.exists():
            p = DATA / "extra" / src
        if not p.exists():
            print(f"  跳过(不存在): {src}")
            continue
        df = norm(p, dcol)
        if df is None:
            continue
        out = DATA / dst
        df.to_csv(out, index=False, encoding="utf-8-sig")
        if p.name != dst:
            p.unlink()
        rng = f"{df['date'].min().date()}~{df['date'].max().date()}"
        print(f"  {src} → {dst}: {len(df)} 行 {rng}")
    # 事件目录清空后删掉
    ex = DATA / "extra"
    if ex.exists() and not any(ex.iterdir()):
        ex.rmdir()
    print("完成")


if __name__ == "__main__":
    main()
