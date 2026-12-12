#!/usr/bin/env python3
"""anlangen 命令行演示：跑通全链路，产出情报日报。

用法：
  python demo.py                 # 离线演示（内置样例，无需网络）
  python demo.py --online        # 在线模式（需自己添加真实网站）
  python demo.py --pro           # 启用专业层（质量评分 + 告警）
"""

from __future__ import annotations

import argparse
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from anlangen.engine import Engine
from anlangen.models import Source, Template
from anlangen.store import Store
from anlangen import __version__


OFFLINE_SOURCES = [
    "https://example.edu.cn/jobs",
    "https://example.gov.cn/policy",
    "https://example-bid.cn/tender",
]


def main():
    ap = argparse.ArgumentParser(description="anlangen 精准情报引擎演示")
    ap.add_argument("--online", action="store_true", help="在线模式（真实抓取）")
    ap.add_argument("--pro", action="store_true", help="启用专业层")
    ap.add_argument("--days", type=int, default=30, help="时间窗天数（默认 30）")
    ap.add_argument("--reset", action="store_true", help="清空本地数据后运行")
    args = ap.parse_args()

    print("=" * 62)
    print(f" anlangen v{__version__} · 精准情报引擎")
    print("=" * 62)
    print(f" 模式：{'在线' if args.online else '离线演示'}　专业层：{'启用' if args.pro else '未启用'}")
    print()

    store = Store()
    if args.reset:
        store.purge()
        print("[*] 已清空本地数据")
        store = Store()

    # 添加信源
    if not store.get_sources():
        print("[*] 添加信源（镜像朝向探测）...")
        engine_probe = Engine(store=store, offline=not args.online)
        for url in OFFLINE_SOURCES:
            info = engine_probe.add_source(Source(url=url, category="校内" if "edu" in url else "国内"))
            print(f"    {url}")
            print(f"      朝向={info['orientation']}　证据={info['evidence']}")
    else:
        print(f"[*] 使用已有 {len(store.get_sources())} 个信源")

    # 画像推演演示
    print()
    print("[*] 画像推演（课表/工作安排 → 初版模板，人可改）...")
    engine = Engine(store=store, use_pro=args.pro, offline=not args.online)
    p = engine.infer_profile("周一二四金融学课程，周五实习准备，关注校招")
    print(f"    推演群体：{p.group_hint}")
    print(f"    关键词：{', '.join(p.keywords)}")

    # 专业层：配置告警规则
    if args.pro and engine._pro:
        try:
            from anlangen.pro.alerting import AlertRule
            engine._pro["alert"].add_rule(AlertRule(
                name="实习高优先", keywords=["实习", "校招", "截止"],
                min_quality=0.5, level="normal"))
            engine._pro["alert"].add_rule(AlertRule(
                name="招标商机", keywords=["招标", "预算", "投标"],
                min_quality=0.5, level="normal"))
            print("[*] 已加载 2 条专业层告警规则")
        except Exception as e:
            print(f"[!] 告警规则加载失败：{e}")

    # 运行主链
    print()
    print("[*] 跑主链：发现 → 抽取 → 时间窗 → 提炼 ...")
    result = engine.run(days=args.days, template=Template.internship())
    intel = result["intel"]
    print(f"    抽取器：{result['extractor']}")
    print(f"    采集统计：访问 {result['stats']['visits']} 站，错误 {result['stats']['errors']}")
    print(f"    产出情报：{len(intel)} 条")

    if result.get("pro_stats"):
        ps = result["pro_stats"]
        print(f"    专业层质量分层：{ps['quality_grades']}")
        print(f"    告警分级：{ps['alerts']}")

    print()
    print("-" * 62)
    print("情报卡片（按相关度排序）：")
    print("-" * 62)
    for i, x in enumerate(intel, 1):
        print(f"\n{i}. {x['title']}")
        print(f"   来源={x['source']}　相关度={x['score']:.2f}　时间={x['publish_time'] or '未知'}({x['time_source']})")
        for k, v in x["fields"].items():
            print(f"   · {k}: {v}")
        for h in x["highlights"][:2]:
            print(f"   · 重点: {h[:50]}")
        print(f"   依据: {x['reason']}")

    print()
    print("=" * 62)
    print("完整情报日报已写入 data/report.md")
    print("=" * 62)


if __name__ == "__main__":
    main()
