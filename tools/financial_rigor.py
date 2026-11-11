#!/usr/bin/env python3
"""
金融严谨性工具 — 杜绝LLM心算误差
用于投资研究报告中的数据交叉验证和精确计算
"""

import argparse
import json
import sys
from decimal import Decimal, ROUND_HALF_UP, InvalidOperation


def pct_diff(a, b):
    """计算两个数值的百分比差异"""
    if b == 0:
        return float('inf') if a != 0 else 0
    return abs((a - b) / b) * 100


def status_str(diff_pct):
    """返回差异状态"""
    if diff_pct <= 1:
        return "✅ 通过（偏差 ≤ 1%）"
    elif diff_pct <= 3:
        return "⚠️ 警告（偏差 1%~3%）"
    else:
        return "❌ 失败（偏差 > 3%）"


def fmt_num(n, unit=""):
    """格式化数字"""
    if n is None:
        return "N/A"
    if isinstance(n, float):
        return f"{n:,.2f}{unit}"
    return f"{n:,}{unit}"


def cmd_verify_market_cap(args):
    """验算市值：股价 × 总股本"""
    try:
        price = Decimal(str(args.price))
        shares = Decimal(str(args.shares))
        reported = Decimal(str(args.reported))
    except (InvalidOperation, ValueError) as e:
        print(f"❌ 参数解析错误：{e}")
        sys.exit(1)

    computed = price * shares
    diff_pct = pct_diff(float(computed), float(reported))

    print(f"\n{'='*60}")
    print(f"市值验算报告")
    print(f"{'='*60}")
    print(f"  股价:       {fmt_num(float(price))} {args.currency}")
    print(f"  总股本:     {fmt_num(float(shares), '亿股') if float(shares) < 100 else fmt_num(float(shares), '万股')}")
    print(f"  计算市值:   {fmt_num(float(computed), '亿' + args.currency)}")
    print(f"  报告市值:   {fmt_num(float(reported), '亿' + args.currency)}")
    print(f"  偏差:       {diff_pct:.4f}%")
    print(f"  判定:       {status_str(diff_pct)}")

    if diff_pct > 10:
        print(f"\n⚠️ 偏差超过10%，请检查：")
        print(f"  1. 总股本单位是否正确？（亿股 vs 万股 vs 股）")
        print(f"  2. 币种是否一致？")
        print(f"  3. 股价是否为最近交易日收盘价？")
        print(f"  4. 是否使用了含限售股的总股本？")

    result = {
        "field": "市值",
        "currency": args.currency,
        "price": float(price),
        "shares": float(shares),
        "computed_market_cap": float(computed),
        "reported_market_cap": float(reported),
        "diff_pct": round(diff_pct, 4),
        "status": "pass" if diff_pct <= 1 else ("warn" if diff_pct <= 3 else "fail")
    }
    return result


def cmd_cross_validate(args):
    """关键数据多源交叉验证"""
    try:
        values = json.loads(args.values)
    except json.JSONDecodeError as e:
        print(f"❌ JSON解析错误：{e}")
        sys.exit(1)

    if len(values) < 2:
        print(f"❌ 至少需要2个数据源，当前仅{len(values)}个")
        sys.exit(1)

    sources = list(values.keys())
    nums = [float(v) for v in values.values()]

    # 找最大最小值
    max_val = max(nums)
    min_val = min(nums)
    diff_pct = pct_diff(max_val, min_val)

    print(f"\n{'='*60}")
    print(f"交叉验证报告 — {args.field}")
    print(f"{'='*60}")
    for src, val in values.items():
        print(f"  {src}: {fmt_num(val, args.unit)}")
    print(f"  最大差异:   {diff_pct:.4f}%")
    print(f"  判定:       {status_str(diff_pct)}")

    if diff_pct > 1:
        print(f"\n  差异分析：")
        print(f"    均值: {fmt_num(sum(nums)/len(nums), args.unit)}")
        print(f"    中位数: {fmt_num(sorted(nums)[len(nums)//2], args.unit)}")
        print(f"    建议：优先采用公司年报/交易所数据")

    result = {
        "field": args.field,
        "unit": args.unit,
        "sources": values,
        "max_diff_pct": round(diff_pct, 4),
        "mean": round(sum(nums) / len(nums), 4),
        "status": "pass" if diff_pct <= 1 else ("warn" if diff_pct <= 3 else "fail")
    }
    return result


def cmd_verify_valuation(args):
    """估值指标精确验算"""
    try:
        price = Decimal(str(args.price)) if args.price else None
        eps = Decimal(str(args.eps)) if args.eps else None
        bvps = Decimal(str(args.bvps)) if args.bvps else None
        fcf_per_share = Decimal(str(args.fcf_per_share)) if args.fcf_per_share else None
        dividend = Decimal(str(args.dividend)) if args.dividend else None
    except (InvalidOperation, ValueError) as e:
        print(f"❌ 参数解析错误：{e}")
        sys.exit(1)

    print(f"\n{'='*60}")
    print(f"估值指标精确验算")
    print(f"{'='*60}")
    print(f"  输入股价:   {float(price):.2f}" if price else "  股价: N/A")

    results = {}

    if price and eps and float(eps) != 0:
        pe = float(price) / float(eps)
        results["PE"] = round(pe, 2)
        print(f"  PE (P/EPS): {pe:.2f}")

    if price and bvps and float(bvps) != 0:
        pb = float(price) / float(bvps)
        results["PB"] = round(pb, 2)
        print(f"  PB (P/BVPS): {pb:.2f}")

    if price and fcf_per_share and float(fcf_per_share) != 0:
        fcf_yield = (float(fcf_per_share) / float(price)) * 100
        results["FCF_Yield"] = round(fcf_yield, 2)
        print(f"  FCF Yield:  {fcf_yield:.2f}%")

    if price and dividend:
        div_yield = (float(dividend) / float(price)) * 100
        results["Dividend_Yield"] = round(div_yield, 2)
        print(f"  股息率:     {div_yield:.2f}%")

    if eps and bvps and float(bvps) != 0:
        roe = (float(eps) / float(bvps)) * 100
        results["ROE"] = round(roe, 2)
        print(f"  ROE (EPS/BVPS): {roe:.2f}%")

    print(f"\n  所有计算结果: {json.dumps(results, ensure_ascii=False)}")
    return results


def cmd_three_scenario(args):
    """三情景估值模型"""
    try:
        price = Decimal(str(args.price))
        eps = Decimal(str(args.eps))
        shares = Decimal(str(args.shares))
        growth_rates = [Decimal(str(g)) for g in args.growth]
        pe_targets = [Decimal(str(p)) for p in args.pe]
    except (InvalidOperation, ValueError) as e:
        print(f"❌ 参数解析错误：{e}")
        sys.exit(1)

    if len(growth_rates) != 3 or len(pe_targets) != 3:
        print("❌ growth和pe参数各需3个值（乐观、中性、悲观）")
        sys.exit(1)

    years = int(args.years)
    labels = ["乐观", "中性", "悲观"]

    print(f"\n{'='*60}")
    print(f"三情景估值模型（{years}年预测）")
    print(f"{'='*60}")
    print(f"  当前股价:   {float(price):.2f} {args.currency}")
    print(f"  当前EPS:    {float(eps):.2f} {args.currency}")
    print(f"  总股本:     {float(shares):.2f} 亿股")
    print()

    full_results = []

    for i, (g, pe_t, label) in enumerate(zip(growth_rates, pe_targets, labels)):
        # 计算第N年EPS
        future_eps = float(eps)
        for y in range(years):
            future_eps *= (1 + float(g))
        future_eps = round(future_eps, 4)

        # 计算目标价
        target_price = future_eps * float(pe_t)
        target_price = round(target_price, 2)

        # 计算市值
        market_cap = target_price * float(shares)
        market_cap = round(market_cap, 2)

        # 计算年化回报
        annual_return = ((target_price / float(price)) ** (1 / years) - 1) * 100
        annual_return = round(annual_return, 2)

        # 总回报
        total_return = ((target_price / float(price)) - 1) * 100
        total_return = round(total_return, 2)

        print(f"  【{label}情景】增速{growth_rates[i]} PE {pe_targets[i]}x")
        print(f"    第{years}年EPS:     {future_eps:.2f} {args.currency}")
        print(f"    目标股价:          {target_price:.2f} {args.currency}")
        print(f"    目标市值:          {market_cap:.2f} 亿{args.currency}")
        print(f"    年化回报率:        {annual_return}%")
        print(f"    总回报率:          {total_return}%")
        print()

        full_results.append({
            "scenario": label,
            "growth_rate": float(growth_rates[i]),
            "target_pe": float(pe_targets[i]),
            f"eps_year_{years}": future_eps,
            "target_price": target_price,
            "target_market_cap": market_cap,
            "annual_return_pct": annual_return,
            "total_return_pct": total_return
        })

    result = {
        "currency": args.currency,
        "current_price": float(price),
        "current_eps": float(eps),
        "shares_billion": float(shares),
        "years": years,
        "scenarios": full_results
    }

    return result


def main():
    parser = argparse.ArgumentParser(description="金融严谨性工具")
    subparsers = parser.add_subparsers(dest="command", help="子命令")

    # verify-market-cap
    p_mc = subparsers.add_parser("verify-market-cap", help="验算市值")
    p_mc.add_argument("--price", type=str, required=True, help="股价")
    p_mc.add_argument("--shares", type=str, required=True, help="总股本（亿股）")
    p_mc.add_argument("--reported", type=str, required=True, help="报告市值（亿）")
    p_mc.add_argument("--currency", type=str, default="人民币", help="币种")

    # cross-validate
    p_cv = subparsers.add_parser("cross-validate", help="多源交叉验证")
    p_cv.add_argument("--field", type=str, required=True, help="字段名")
    p_cv.add_argument("--values", type=str, required=True, help="JSON格式的各来源数值")
    p_cv.add_argument("--unit", type=str, default="", help="单位")

    # verify-valuation
    p_vv = subparsers.add_parser("verify-valuation", help="估值指标验算")
    p_vv.add_argument("--price", type=str, required=True, help="股价")
    p_vv.add_argument("--eps", type=str, default=None, help="每股收益")
    p_vv.add_argument("--bvps", type=str, default=None, help="每股净资产")
    p_vv.add_argument("--fcf-per-share", type=str, default=None, help="每股自由现金流")
    p_vv.add_argument("--dividend", type=str, default=None, help="每股股息")

    # three-scenario
    p_ts = subparsers.add_parser("three-scenario", help="三情景估值")
    p_ts.add_argument("--price", type=str, required=True, help="当前股价")
    p_ts.add_argument("--eps", type=str, required=True, help="当前EPS")
    p_ts.add_argument("--shares", type=str, required=True, help="总股本（亿股）")
    p_ts.add_argument("--growth", type=str, nargs=3, required=True, help="三情景增速（乐观 中性 悲观）")
    p_ts.add_argument("--pe", type=str, nargs=3, required=True, help="三情景PE（乐观 中性 悲观）")
    p_ts.add_argument("--years", type=int, default=3, help="预测年限")
    p_ts.add_argument("--currency", type=str, default="人民币", help="币种")

    args = parser.parse_args()

    if args.command == "verify-market-cap":
        result = cmd_verify_market_cap(args)
    elif args.command == "cross-validate":
        result = cmd_cross_validate(args)
    elif args.command == "verify-valuation":
        result = cmd_verify_valuation(args)
    elif args.command == "three-scenario":
        result = cmd_three_scenario(args)
    else:
        parser.print_help()
        sys.exit(1)

    # 输出JSON结果到stdout
    print(f"\n[JSON_RESULT] {json.dumps(result, ensure_ascii=False)}")


if __name__ == "__main__":
    main()
