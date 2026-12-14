"""分类目录：领域名 → 字段模板 + 初始关键词。

为什么要有这一层：模板不该写死在代码里。用户的 100 多个分类是**数据**，
换一份表就换一套模板，不需要改代码；领域名和模板是同一个条目的两个面。

两份数据，近的优先：
  1. ``data/categories.json``（现场替换，用 ``python -m anlangen.catalog --import 表.csv`` 导入）
  2. ``anlangen/categories_seed.json``（出厂样例 12 条，仓库自带）

还有一条硬约束：**补全永远不许返回空**。旧规则词表是白名单，打「考研」不在表里就只剩
「通知/公告」这类泛词，看起来像没反应。这里的兜底是「拆词 × 领域后缀」，
先给词面，再让模型去补词义——模型不可用时也至少能采到东西。
"""

from __future__ import annotations

import csv
import json
import os
import re
import sys
import threading
from typing import Dict, List, Optional

_PKG = os.path.dirname(os.path.abspath(__file__))
SEED_FILE = os.path.join(_PKG, "categories_seed.json")

_LOCK = threading.Lock()
_CACHE = {"path": "", "mtime": None, "cats": []}

# 兜底后缀：跟任何领域词拼起来都是「页面上真会出现的标题词」，不是无意义长尾
_TAIL = ("通知", "公告", "要求", "条件", "时间", "名单", "流程", "公示")
_SPLIT = re.compile(r"[\s,，、;；/|·的]+")
_FILLER = ("最好", "我想", "帮我", "需要", "麻烦", "请问", "想要", "希望", "能不能", "有没有",
           "什么时候", "怎么", "如何", "哪些", "哪里", "多少", "是否", "可以")


def data_file() -> str:
    """现场可改的那份。默认 data/categories.json，可用环境变量指向别处。"""
    env = (os.environ.get("ANLANGEN_CATEGORIES") or "").strip()
    if env:
        return env
    return os.path.join(os.path.dirname(_PKG), "data", "categories.json")


def _clean_list(v, cap: int = 24) -> List[str]:
    if isinstance(v, str):
        v = re.split(r"[|;；,，\s]+", v)
    out = []
    for x in (v or []):
        s = str(x or "").strip()
        if s and s not in out:
            out.append(s[:40])
        if len(out) >= cap:
            break
    return out


def _normalize(row: Dict) -> Optional[Dict]:
    name = str((row or {}).get("name") or (row or {}).get("分类") or "").strip()
    if not name:
        return None
    return {
        "name": name,
        "parent": str(row.get("parent") or row.get("上位分类") or "").strip(),
        "aliases": _clean_list(row.get("aliases") or row.get("别名"), 8),
        "fields": _clean_list(row.get("fields") or row.get("字段模板"), 12),
        "keywords": _clean_list(row.get("keywords") or row.get("初始关键词"), 24),
        "sources": _clean_list(row.get("sources") or row.get("建议信源"), 8),
        "description": str(row.get("description") or row.get("说明") or "").strip(),
    }


def load(path: Optional[str] = None) -> List[Dict]:
    """读目录，带 mtime 缓存：现场改 JSON 不用重启。"""
    p = path or data_file()
    if not os.path.exists(p):
        p = SEED_FILE
    try:
        mtime = os.path.getmtime(p)
    except OSError:
        return []
    with _LOCK:
        if _CACHE["path"] == p and _CACHE["mtime"] == mtime:
            return _CACHE["cats"]
        try:
            with open(p, encoding="utf-8") as f:
                raw = json.load(f)
        except (OSError, ValueError):
            return []
        rows = raw.get("categories") if isinstance(raw, dict) else raw
        cats = [c for c in (_normalize(r) for r in (rows or [])) if c]
        _CACHE.update(path=p, mtime=mtime, cats=cats)
        return cats


def names() -> List[str]:
    return [c["name"] for c in load()]


def match(text: str) -> Optional[Dict]:
    """最长命中：文本里出现的分类名/别名，取最长那个（「考研报名」优先于「考研」）。"""
    text = (text or "").strip()
    if not text:
        return None
    best, best_len = None, 0
    for c in load():
        for key in [c["name"]] + c["aliases"]:
            if key and key in text and len(key) > best_len:
                best, best_len = c, len(key)
    return best


def _words(text: str) -> List[str]:
    """把一句需求拆成能当检索词的小段：去掉「最好/我想/帮我」这类口语壳。"""
    out = []
    for w in _SPLIT.split(text or ""):
        w = w.strip()
        if not (2 <= len(w) <= 8) or w in out:
            continue
        if w.endswith(("了", "吗", "呢")) or any(f in w for f in _FILLER):
            continue
        out.append(w)
    return out


def expand(text: str, limit: int = 12) -> Dict:
    """一句需求/一个领域词 → 关键词表。命中分类就用分类词表，没命中就拆词补后缀。

    返回 ``category`` 让前端能说清「这批词是词典给的还是拆出来的」——
    黑箱是上一版最招人烦的地方。
    """
    text = (text or "").strip()
    limit = max(4, min(24, limit))
    cat = match(text)
    words = _words(text)
    kws: List[str] = []

    def push(x: str) -> None:
        x = (x or "").strip()
        if 2 <= len(x) <= 24 and x.lower() not in {k.lower() for k in kws}:
            kws.append(x)

    for w in words:
        push(w)
    if cat:
        for k in cat["keywords"]:
            push(k)
        for a in cat["aliases"]:
            push(a)
    else:
        for w in words[:3]:
            for t in _TAIL[:6]:
                push(w + t)
        for t in ("截止时间", "报名入口", "结果公示"):
            push(t)
    if text and len(text) <= 10:
        push(text)
    return {"keywords": kws[:limit], "category": cat["name"] if cat else "",
            "source": "dict" if cat else "split"}


# ---------------------------------------------------------------- 导入
_CSV_COLS = {"name": ("分类", "name", "领域名", "模板"),
             "aliases": ("别名", "aliases"),
             "parent": ("上位分类", "parent"),
             "fields": ("字段模板", "fields"),
             "keywords": ("初始关键词", "keywords", "关键词"),
             "sources": ("建议信源", "sources"),
             "description": ("说明", "description", "描述")}


def read_table(path: str) -> List[Dict]:
    """CSV / JSON 都能吃。CSV 允许中文表头，分隔符在单元格里用 | 或 ; 。"""
    if path.lower().endswith(".json"):
        with open(path, encoding="utf-8") as f:
            raw = json.load(f)
        rows = raw.get("categories") if isinstance(raw, dict) else raw
        return [c for c in (_normalize(r) for r in (rows or [])) if c]
    rows = []
    with open(path, encoding="utf-8-sig", newline="") as f:
        for raw in csv.DictReader(f):
            row = {}
            for key, cols in _CSV_COLS.items():
                for col in cols:
                    if col in raw and (raw.get(col) or "").strip():
                        row[key] = raw[col]
                        break
            n = _normalize(row)
            if n:
                rows.append(n)
    return rows


def save(cats: List[Dict], path: Optional[str] = None) -> str:
    p = path or data_file()
    os.makedirs(os.path.dirname(p), exist_ok=True)
    payload = {"_note": "由 python -m anlangen.catalog --import 生成；改完即时生效（按 mtime 重载）。",
               "version": 1, "categories": cats}
    with open(p, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)
    with _LOCK:
        _CACHE.update(path="", mtime=None, cats=[])
    return p


def merge(old: List[Dict], new: List[Dict]) -> List[Dict]:
    """按 name 覆盖：新表是准，旧表里新表没有的保留（导入不该删掉别人加的分类）。"""
    by = {c["name"]: c for c in old}
    order = [c["name"] for c in old]
    for c in new:
        if c["name"] not in by:
            order.append(c["name"])
        by[c["name"]] = c
    return [by[n] for n in order]


def _main(argv: List[str]) -> int:
    if not argv or argv[0] in ("-l", "--list"):
        cats = load()
        for c in cats:
            print("%-6s %-4s %2d 字段 %2d 词  %s" % (c["name"], c["parent"] or "-",
                                                   len(c["fields"]), len(c["keywords"]),
                                                   c["description"]))
        print("共 %d 条 · %s" % (len(cats), data_file()))
        return 0
    if argv[0] in ("-i", "--import") and len(argv) > 1:
        new = read_table(argv[1])
        if not new:
            print("没读到分类：表头要有 分类/初始关键词 两列（可用 | 分隔多个值）")
            return 1
        out = save(merge(load(), new))
        print("导入 %d 条 · 现有 %d 条 · %s" % (len(new), len(load(out)), out))
        return 0
    print(__doc__)
    return 0


if __name__ == "__main__":
    sys.exit(_main(sys.argv[1:]))
