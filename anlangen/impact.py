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
        "persons": stats.get("persons", 0),                 # 指纹归并后的独立真人
        "devices": stats.get("devices", 0),
        "per_person": stats.get("per_person", 0),
        "merged": stats.get("merged", 0),
        "signed": stats.get("signed", 0),
        "legacy": stats.get("legacy", 0),
        "networks": stats.get("networks", 0),
        "tamper": stats.get("tamper", 0),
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
        f"| 独立真人 | {m['persons']} | 指纹归并（同一人换浏览器/清缓存仍算一个） |",
        f"| 已验证设备 | {m['signed']} | 服务端签名令牌，改一位即失效 |",
        f"| 指纹归并 | {m['merged']} 人 | 一人用过多个设备号 |",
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


def html_report(ov: Dict, tables: Dict | None = None) -> str:
    """单文件离线报告：样式内嵌、无需服务器，双击就能给企业或面试官看。"""
    m, e = ov["measured"], ov["estimate"]
    a, p = e["assumptions"], e["parts_minutes"]
    tables = tables or {}
    maxd = max([d.get("e", 0) for d in (ov.get("daily") or [])] or [1]) or 1

    def card(k, v, d=""):
        return (f'<div class="c"><div class="k">{_h(k)}</div>'
                f'<div class="v">{_h(v)}</div><div class="d">{_h(d)}</div></div>')

    bars = "".join(
        f'<i style="height:{max(2, round(d.get("e", 0) / maxd * 100))}%" '
        f'title="{_h(d.get("d"))}：{d.get("e", 0)} 次 / {d.get("v", 0)} 台"></i>'
        for d in (ov.get("daily") or [])) or '<span class="mut">暂无记录</span>'

    kind_rows = "".join(f"<tr><td>{_h(k['kind'])}</td><td>{k['n']}</td></tr>"
                        for k in ov.get("by_kind") or [])
    recent_rows = "".join(
        f"<tr><td class='mono'>{_h(r.get('ts'))}</td><td class='mono'>{_h(r.get('vid'))}</td>"
        f"<td>{_h(r.get('kind'))}</td><td>{_h(r.get('detail'))}</td></tr>"
        for r in (ov.get("recent") or [])[:25])

    return f"""<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>anlangen 使用与效率报告</title>
<style>
:root{{--paper:#F7F5EF;--card:#FFFDF8;--ink:#1C1B19;--ink2:#6B6862;--acc:#2E7D6B;--line:#DAD6CC}}
*{{box-sizing:border-box}}
body{{margin:0;background:var(--paper);color:var(--ink);
font:14px/1.75 -apple-system,"Segoe UI","PingFang SC",sans-serif}}
.wrap{{max-width:940px;margin:0 auto;padding:44px 24px 70px}}
h1{{font-family:Georgia,"Songti SC",serif;font-weight:400;font-size:34px;margin:0 0 6px}}
h2{{font-family:Georgia,"Songti SC",serif;font-weight:400;font-size:19px;margin:34px 0 8px}}
.mut{{color:var(--ink2);font-size:12px}}
.grid{{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:2px;
background:var(--line);border:1px solid var(--line);margin:18px 0}}
.c{{background:var(--card);padding:14px 16px}}
.c .k{{font-size:11px;color:var(--ink2)}}
.c .v{{font-family:Georgia,serif;font-size:27px;color:var(--acc);line-height:1.2}}
.c .d{{font-size:10px;color:var(--ink2)}}
.est{{border:1px solid var(--line);background:var(--card);padding:18px;margin:16px 0}}
.row{{display:flex;justify-content:space-between;gap:14px;border-bottom:1px dashed var(--line);
padding:7px 0;font-size:12px}}
.big{{font-family:Georgia,serif;font-size:32px;color:var(--acc);margin-top:10px}}
.spark{{display:flex;align-items:flex-end;gap:3px;height:90px;border-bottom:1px solid var(--line)}}
.spark i{{flex:1;background:var(--acc);opacity:.55;min-height:2px}}
table{{width:100%;border-collapse:collapse;font-size:12px;margin-top:8px}}
th,td{{border-bottom:1px solid var(--line);padding:5px 8px;text-align:left}}
th{{color:var(--ink2);font-weight:400}}
.mono{{font-family:ui-monospace,monospace;font-size:10px;color:var(--ink2)}}
.note{{font-size:11px;color:var(--ink2);border-left:2px solid var(--acc);padding-left:10px;margin:10px 0}}
footer{{margin-top:40px;border-top:1px solid var(--line);padding-top:12px;font-size:11px;color:var(--ink2)}}
</style></head><body><div class="wrap">
<h1>anlangen · 使用与效率报告</h1>
<p class="mut">生成时间 {_h(ov.get('generated_at'))}　首次记录 {_h(m.get('first_seen') or '—')}
　最近 {_h(m.get('last_seen') or '—')}　数据源：本机 SQLite，匿名设备号，无 IP 原文、无内容</p>

<h2>一、真实使用（实测）</h2>
<div class="grid">
{card('独立真人', m.get('persons', 0), '指纹归并后的真人数量')}
{card('已验证设备', m.get('signed', 0), '服务端签名令牌')}
{card('一人多设备', m.get('merged', 0), '换浏览器/清缓存仍归为一人')}
{card('采集任务', m.get('runs', 0), '按限速真实执行')}
{card('提炼情报', m.get('intel', 0), '通过时间窗与抽取')}
{card('圈定信源', m.get('sources', 0), '用户自己选的网站')}
{card('待办完成', str(m.get('todos_done', 0)) + '/' + str(m.get('todos', 0)), '每日 To Do')}
{card('众包贡献', str(m.get('contrib_adds', 0)) + ' 次', str(m.get('contrib_sites', 0)) + ' 个站')}
</div>

<h2>二、效率估算（口径可复算）</h2>
<div class="est">
<div class="row"><span>每轮采集替代人工逐个翻站</span><span><b>{a['manual_min_per_run']}</b> 分钟 × {m.get('runs', 0)} 轮 = {p['collect']} 分钟</span></div>
<div class="row"><span>每条情报替代人工通读</span><span><b>{a['read_min_per_item']}</b> 分钟 × {m.get('intel', 0)} 条 = {p['read']} 分钟</span></div>
<div class="row"><span>每次登记信源替代查找录入</span><span><b>{a['add_min_per_source']}</b> 分钟 × {m.get('contrib_adds', 0) + m.get('manual_adds', 0)} 次 = {p['register']} 分钟</span></div>
<div class="big">≈ {e['saved_hours']} 小时</div>
<p class="note">三个系数是假设，写在这里供任何人复算；实测栏（人数、任务数、情报数）不含估算成分。</p>
</div>

<h2>三、近 30 天活跃</h2>
<div class="spark">{bars}</div>
<p class="mut">每根柱一天，悬停看当天动作数与设备数。</p>

<h2>四、动作分布</h2>
<table><tr><th>动作</th><th>次数</th></tr>{kind_rows}</table>

<h2>五、最近记录</h2>
<table><tr><th>时间</th><th>设备</th><th>动作</th><th>详情</th></tr>{recent_rows}</table>

<h2>六、这份数字可信在哪</h2>
<p class="note">设备号由服务端 HMAC 签名，用户改一位即验签失败（已记录 {m.get('tamper', 0)} 次篡改尝试）；
同一个人清缓存或换浏览器后，用弱指纹（canvas/时区/语言/屏幕/平台）重新归并到同一个「人」，
本次归并了 {m.get('merged', 0)} 人。我们只证明「有一个真实浏览器在使用」，不指认使用者是谁，也不存 IP 原文。</p>

<footer>anlangen · 零依赖 · 合规优先　本文件可离线打开，导出即代表你主动对外披露。</footer>
</div></body></html>"""


def _h(v) -> str:
    return (str(v).replace("&", "&amp;").replace("<", "&lt;")
            .replace(">", "&gt;").replace('"', "&quot;"))
