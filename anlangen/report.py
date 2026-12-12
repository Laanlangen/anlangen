"""情报日报生成：把提炼后的 Intel 排成一份可打印的 Markdown 日报。"""

from __future__ import annotations

from datetime import datetime
from typing import List, Optional

from .models import Intel
from .config import REVIEW_INTERVALS


def generate(intel: List[Intel], title: str = "anlangen 情报日报",
             template_name: str = "") -> str:
    """生成 Markdown 日报。intel 应已按 score 排序。"""
    now = datetime.now().strftime("%Y-%m-%d %H:%M")
    lines = [
        f"# {title}",
        "",
        f"> 生成时间：{now}　|　情报条数：{len(intel)}"
        + (f"　|　模板：{template_name}" if template_name else ""),
        "",
        "---",
        "",
    ]
    if not intel:
        lines.append("_暂无符合时间窗的情报。可放宽时间窗或添加更多信源。_")
        return "\n".join(lines)

    for i, x in enumerate(intel, 1):
        lines.append(f"## {i}. {x.title}")
        lines.append("")
        lines.append(f"- **来源**：{x.source}")
        lines.append(f"- **时间**：{x.publish_time or '未知'}（{x.time_source or '兜底'}）")
        lines.append(f"- **相关度**：{x.score:.2f}")
        if x.fields:
            lines.append("- **重点字段**：")
            for k, v in x.fields.items():
                lines.append(f"  - {k}：{v}")
        if x.highlights:
            lines.append("- **重点摘录**：")
            for h in x.highlights:
                lines.append(f"  - {h}")
        lines.append(f"- **判定依据**：{x.reason}")
        lines.append(f"- **链接**：{x.url}")
        lines.append("")

    lines += [
        "---",
        "",
        f"_重要情报回看节奏：第 {REVIEW_INTERVALS[0]}/{REVIEW_INTERVALS[1]}/"
        f"{REVIEW_INTERVALS[2]}/{REVIEW_INTERVALS[3]} 天（借鉴记忆科学间隔规律）_",
    ]
    return "\n".join(lines)
