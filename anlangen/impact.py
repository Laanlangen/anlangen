"""站主看板：把匿名使用记录算成「这个工具替人省了多少时间」，并支持整份导出。

一条底线：这里所有数字都来自真实记录（visits / events / todos / contributions），
估算部分单独标注口径，不把估算混进实测。导出的 JSON/Markdown 就是为了放进
GitHub 当履历、给企业看效果——数字经得起追问，才有说服力。
"""

from __future__ import annotations

import json
import os
from datetime import datetime
from typing import Dict

# 估算口径可改：这三个数决定「省了多少分钟」，所以在看板上明写、可调、可解释
DEFAULT_ASSUMPTIONS = {
    "manual_min_per_run": 25,     # 以前人工逐个翻站 + 摘录一遍要多久
    "read_min_per_item": 3,       # 一条情报人工读一遍要多久
    "add_min_per_source": 4,      # 手工登记一个信源（找网址、验证、录入）要多久
}


def overview(stats: Dict, assumptions: Dict | None = None, intel: int = 0) -> Dict:
    a = dict(DEFAULT_ASSUMPTIONS)
    a.update({k: v for k, v in (assumptions or {}).items() if isinstance(v, (int, float))})
    kinds = {k["kind"]: k["n"] for k in stats.get("events", [])}
    runs = int(kinds.get("run_start", 0))
    imports = int(kinds.get("import_sites", 0))
    adds = int(kinds.get("add_source", 0))

    # 实测部分
    measured = {
        "visitors": stats.get("visitors", 0),               # 独立设备数（不含 IP）
        "active_7d": stats.get("active_7d", 0),
        "events": stats.get("events_total", 0),
        "runs": runs,
        "intel": int(intel or 0),
        "sources": stats.get("sources", 0),
        "todos": stats.get("todos", 0),
        "todos_done": stats.get("todos_done", 0),
        "blocks": stats.get("blocks", 0),
        "contrib_sites": stats.get("contrib_sites", 0),
        "contrib_adds": stats.get("contrib_adds", 0),
        "import_batches": imports,
        "manual_adds": adds,
        "first_seen": stats.get("first_seen", ""),
        "last_seen": stats.get("last_seen", ""),
    }

    # 估算部分：口径写清楚，别当成实测
    parts = {
        "collect": round(runs * a["manual_min_per_run"]),
        "read": round(measured["intel"] * a["read_min_per_item"]),
        "register": round((measured["contrib_adds"] + measured["manual_adds"]) * a["add_min_per_source"]),
    }
    saved = sum(parts.values())
    return {
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "measured": measured,
        "estimate": {"assumptions": a, "parts_minutes": parts,
                     "saved_minutes": saved, "saved_hours": round(saved / 60, 1)},
        "daily": stats.get("daily", []),
        "by_kind": stats.get("events", []),
        "recent": stats.get("recent", []),
    }


def markdown(ov: Dict) -> str:
    """给 GitHub README / 简历附件用的 Markdown：表格 + 口径说明。"""
    m, e = ov["measured"], ov["estimate"]
    a, p = e["assumptions"], e["parts_minutes"]
    lines = [
        "## 使用与效率记录",
        "",
        f"> 统计时间：{ov['generated_at']}　数据来源：本机 SQLite 真实记录（匿名设备号，不含 IP 与内容）",
        "",
        "| 指标 | 数值 | 说明 |",
        "| --- | --- | --- |",
        f"| 独立使用者 | {m['visitors']} | 按设备号去重 |",
        f"| 近 7 天活跃 | {m['active_7d']} | 有操作记录的设备 |",
        f"| 采集任务 | {m['runs']} | 按文档限速真实执行的轮次 |",
        f"| 提炼情报 | {m['intel']} | 通过时间窗与正文抽取筛出 |",
        f"| 圈定信源 | {m['sources']} | 用户自己选定的网站 |",
        f"| 待办完成 | {m['todos_done']}/{m['todos']} | 每日 To Do |",
        f"| 众包贡献 | {m['contrib_adds']} 次 / {m['contrib_sites']} 站 | 匿名汇总 |",
        "",
        "### 效率估算（口径可复算）",
        "",
        f"- 每轮采集替代人工逐个翻站：{a['manual_min_per_run']} 分钟 × {m['runs']} 轮 = **{p['collect']} 分钟**",
        f"- 每条情报替代人工通读：{a['read_min_per_item']} 分钟 × {m['intel']} 条 = **{p['read']} 分钟**",
        f"- 每次登记信源替代人工查找录入：{a['add_min_per_source']} 分钟 × "
        f"{m['contrib_adds'] + m['manual_adds']} 次 = **{p['register']} 分钟**",
        "",
        f"**合计节省约 {e['saved_hours']} 小时**（{e['saved_minutes']} 分钟）。",
        "",
        "_注：上面三条估算系数在看板里可调，实测值（人数、任务数、情报数）不含估算成分。_",
        "",
    ]
    return "\n".join(lines)


def bundle(stats: Dict, ov: Dict, tables: Dict) -> Dict:
    return {"schema": "anlangen.impact/1", "overview": ov,
            "stats": stats, "tables": tables}


def write_snapshot(path: str, data: Dict) -> str:
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    return path
