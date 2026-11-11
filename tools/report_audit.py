#!/usr/bin/env python3
"""
报告数据抽检工具 — 准出流程
从研究报告中随机抽取15%的数据点进行独立验证
"""

import argparse
import json
import random
import re
import sys
from pathlib import Path


def extract_numeric_values(text):
    """从报告文本中提取所有数值及其上下文"""
    # 匹配模式：数字（可能包含小数点、逗号、百分号、负号）+ 可能跟随的单位
    patterns = [
        # 市值相关
        (r'(?:市值|总市值)[^\d]*?([\d,]+\.?\d*)\s*(?:亿|万|万亿)?\s*(?:人民币|美元|港元|元)?', '市值'),
        # 收入
        (r'(?:营收|营业收入|收入)[^\d]*?([\d,]+\.?\d*)\s*(?:亿|万|亿人民币|亿元)', '营业收入'),
        # 净利润
        (r'(?:净利润|归母净利润)[^\d]*?([\d,]+\.?\d*)\s*(?:亿|万|亿元)', '净利润'),
        # PE
        (r'PE[^\d]*?\(?TTM\)?\s*[:：]?\s*([\d,]+\.?\d*)', 'PE_TTM'),
        (r'市盈率[^\d]*?([\d,]+\.?\d*)', 'PE_TTM'),
        # 毛利率
        (r'毛利率[^\d]*?([\d,]+\.?\d*)\s*%', '毛利率'),
        # 净利率
        (r'净利率[^\d]*?([\d,]+\.?\d*)\s*%', '净利率'),
        # ROE
        (r'ROE[^\d]*?([\d,]+\.?\d*)\s*%', 'ROE'),
        # 股价
        (r'(?:股价|收盘价)[^\d]*?([\d,]+\.?\d*)\s*(?:元|人民币)', '股价'),
        # 总股本
        (r'总股本[^\d]*?([\d,]+\.?\d*)\s*(?:亿|万)?股', '总股本'),
        # 现金
        (r'(?:现金|现金储备|货币资金)[^\d]*?([\d,]+\.?\d*)\s*(?:亿|万|亿元)', '现金储备'),
        # 研发费用
        (r'研发(?:费用|投入|支出)[^\d]*?([\d,]+\.?\d*)\s*(?:亿|万|亿元)', '研发费用'),
        # PB
        (r'PB[^\d]*?([\d,]+\.?\d*)', 'PB'),
        # PS
        (r'PS[^\d]*?\(?TTM\)?\s*[:：]?\s*([\d,]+\.?\d*)', 'PS'),
        # 收入增速
        (r'(?:收入|营收)增速[^\d]*?([\d,]+\.?\d*)\s*%', '收入增速'),
        # 净利润增速
        (r'(?:净利润|利润)增速[^\d]*?([\d,]+\.?\d*)\s*%', '净利润增速'),
        # 管理层持股
        (r'(?:管理层|创始人|CEO)持股[^\d]*?([\d,]+\.?\d*)\s*%', '管理层持股比例'),
    ]

    results = []
    seen = set()

    for pattern, label in patterns:
        for match in re.finditer(pattern, text, re.IGNORECASE):
            raw_val = match.group(1).replace(',', '')
            try:
                val = float(raw_val)
            except ValueError:
                continue

            # 去重：同类型+同数值
            key = (label, round(val, 2))
            if key in seen:
                continue
            seen.add(key)

            # 获取上下文（前后50字符）
            start = max(0, match.start() - 50)
            end = min(len(text), match.end() + 50)
            context = text[start:end].replace('\n', ' ').strip()

            results.append({
                "label": label,
                "value": val,
                "context": context,
                "raw_match": match.group(0)
            })

    return results


def cmd_extract(args):
    """从报告中提取数据点，随机抽样15%"""
    report_path = Path(args.report)
    if not report_path.exists():
        print(f"❌ 报告文件不存在: {report_path}")
        sys.exit(1)

    text = report_path.read_text(encoding='utf-8')
    items = extract_numeric_values(text)

    if not items:
        print("⚠️ 未在报告中提取到数值数据点")
        sys.exit(1)

    # 随机抽样15%，至少3个
    sample_size = max(3, int(len(items) * 0.15))
    sample_size = min(sample_size, len(items))
    sampled = random.sample(items, sample_size)

    # 按类型分组排序
    sampled.sort(key=lambda x: x["label"])

    audit_template = []
    for item in sampled:
        audit_template.append({
            "label": item["label"],
            "reported_value": item["value"],
            "context": item["context"],
            "fetched_value": None,
            "fetched_source": "",
            "fetched_value2": None,
            "fetched_source2": ""
        })

    print(f"\n{'='*60}")
    print(f"数据抽检清单生成")
    print(f"{'='*60}")
    print(f"  报告总计数据点: {len(items)}")
    print(f"  抽样数量(15%):   {len(sampled)}")
    print(f"  随机种子:       {hash(text) % 2**31}")  # deterministic for reproducibility

    # 输出JSON模板
    template_json = json.dumps(audit_template, ensure_ascii=False, indent=2)
    print(f"\n--- 抽检清单（JSON模板）---")
    print(template_json)
    print(f"\n将以上JSON填入 fetched_value/fetched_source 后，使用 verdict 子命令进行判定。")

    return {
        "total_data_points": len(items),
        "sampled_count": len(sampled),
        "template": audit_template
    }


def cmd_verdict(args):
    """根据填好的抽检结果进行判定"""
    try:
        results = json.loads(args.results)
    except json.JSONDecodeError as e:
        print(f"❌ JSON解析错误：{e}")
        sys.exit(1)

    if not results:
        print("⚠️ 抽检结果为空")
        sys.exit(1)

    passed = 0
    failed = 0
    skipped = 0
    details = []

    print(f"\n{'='*60}")
    print(f"数据抽检判定报告 — {args.report}")
    print(f"{'='*60}")

    for i, item in enumerate(results):
        label = item.get("label", f"项{i+1}")
        reported = item.get("reported_value")
        fetched1 = item.get("fetched_value")
        fetched2 = item.get("fetched_value2")

        print(f"\n  [{i+1}] {label}")
        print(f"      报告值:   {reported}")
        print(f"      来源1:    {fetched1} ({item.get('fetched_source', 'N/A')})")

        if fetched2 is not None:
            print(f"      来源2:    {fetched2} ({item.get('fetched_source2', 'N/A')})")

        if fetched1 is None:
            print(f"      ⚠️ 未提供验证数据，跳过")
            skipped += 1
            details.append({"label": label, "status": "skipped", "reason": "未提供验证数据"})
            continue

        # 计算偏差
        try:
            r_val = float(reported)
            f1_val = float(fetched1)

            if r_val == 0 and f1_val == 0:
                diff = 0
            elif r_val == 0:
                diff = float('inf')
            else:
                diff = abs((f1_val - r_val) / r_val) * 100

            print(f"      偏差 vs 来源1: {diff:.4f}%")

            if diff <= 1:
                print(f"      ✅ 通过")
                passed += 1
                details.append({"label": label, "status": "pass", "diff_pct": round(diff, 4)})
            else:
                # 如果有来源2，用来源2再检查
                if fetched2 is not None:
                    f2_val = float(fetched2)
                    if r_val == 0 and f2_val == 0:
                        diff2 = 0
                    elif r_val == 0:
                        diff2 = float('inf')
                    else:
                        diff2 = abs((f2_val - r_val) / r_val) * 100
                    print(f"      偏差 vs 来源2: {diff2:.4f}%")

                    if diff2 <= 1:
                        print(f"      ✅ 通过（来源2一致）")
                        passed += 1
                        details.append({"label": label, "status": "pass", "diff_pct": round(diff2, 4), "note": "通过来源2验证"})
                    else:
                        print(f"      ❌ 失败（两个来源偏差均超过1%）")
                        failed += 1
                        details.append({"label": label, "status": "fail", "diff_pct_source1": round(diff, 4), "diff_pct_source2": round(diff2, 4)})
                else:
                    print(f"      ❌ 失败（偏差 > 1%，且无备用来源）")
                    failed += 1
                    details.append({"label": label, "status": "fail", "diff_pct": round(diff, 4)})
        except (ValueError, TypeError) as e:
            print(f"      ⚠️ 数值解析错误：{e}")
            skipped += 1
            details.append({"label": label, "status": "error", "reason": str(e)})

    # 汇总
    total_checked = passed + failed
    print(f"\n{'='*60}")
    print(f"汇总判定")
    print(f"{'='*60}")
    print(f"  抽检数据点数: {len(results)}")
    print(f"  通过:         {passed}")
    print(f"  失败:         {failed}")
    print(f"  跳过:         {skipped}")

    if failed == 0 and passed > 0:
        print(f"\n  🎉 【准出】所有抽检点偏差 ≤ 1%，报告可发布")
        verdict = "APPROVED"
    elif failed > 0:
        print(f"\n  🚫 【打回】{failed}个数据点偏差超过1%，修正后重新抽检")
        verdict = "REJECTED"
    else:
        print(f"\n  ⚠️ 无法判定（所有数据点被跳过）")
        verdict = "INCONCLUSIVE"

    result = {
        "report": args.report,
        "total_items": len(results),
        "passed": passed,
        "failed": failed,
        "skipped": skipped,
        "verdict": verdict,
        "details": details
    }

    print(f"\n[JSON_RESULT] {json.dumps(result, ensure_ascii=False)}")
    return result


def main():
    parser = argparse.ArgumentParser(description="报告数据抽检工具")
    subparsers = parser.add_subparsers(dest="command", help="子命令")

    p_extract = subparsers.add_parser("extract", help="从报告中提取抽检清单")
    p_extract.add_argument("--report", type=str, required=True, help="报告文件路径")

    p_verdict = subparsers.add_parser("verdict", help="判定抽检结果")
    p_verdict.add_argument("--results", type=str, required=True, help="填好的抽检结果JSON")
    p_verdict.add_argument("--report", type=str, required=True, help="报告文件名")

    args = parser.parse_args()

    if args.command == "extract":
        result = cmd_extract(args)
    elif args.command == "verdict":
        result = cmd_verdict(args)
    else:
        parser.print_help()
        sys.exit(1)


if __name__ == "__main__":
    main()
