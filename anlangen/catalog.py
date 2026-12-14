"""分类目录（树）：板块 › 类别 › 细分 → 字段模板 + 初始关键词。

为什么是树而不是一张平表：用户的分类会到两三百条。两百项的下拉谁也找不到，
所以数据按**路径**存（``分类路径`` 或 ``上级分类`` + ``分类``），界面逐层展开、
可搜可回退；采集只认最后选中的那个节点。

两份数据，近的优先：
  1. ``data/categories.json``（现场替换：``python -m anlangen.catalog --import 表.csv``）
  2. ``anlangen/categories_seed.json``（出厂样例，五板块 30 多条）

两条硬约束：
- **同名不同枝**要能共存（「补贴」在商业经营和政务合规下是两个节点），所以节点 id 是路径。
- **补全永不为空**：命中节点用它的词表（父节点则并下级的词），没命中就拆词 × 后缀。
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

_TAIL = ("通知", "公告", "要求", "条件", "时间", "名单", "流程", "公示")
_SPLIT = re.compile(r"[\s,，、;；/|·的和与及]+")
_PATH_SEP = re.compile(r"\s*[/>›→]+\s*")
_FILLER = ("最好", "我想", "帮我", "需要", "麻烦", "请问", "想要", "希望", "能不能", "有没有",
           "什么时候", "怎么", "如何", "哪些", "哪里", "多少", "是否", "可以")


def data_file() -> str:
    env = (os.environ.get("ANLANGEN_CATEGORIES") or "").strip()
    if env:
        return env
    return os.path.join(os.path.dirname(_PKG), "data", "categories.json")


def _clean_list(v, cap: int = 24) -> List[str]:
    if isinstance(v, str):
        v = re.split(r"[|;；]+", v)
    out = []
    for x in (v or []):
        s = str(x or "").strip()
        if s and s not in out:
            out.append(s[:40])
        if len(out) >= cap:
            break
    return out


def _path_of(row: Dict) -> List[str]:
    raw = row.get("path") or row.get("分类路径") or row.get("path_text")
    if isinstance(raw, str):
        return [x for x in _PATH_SEP.split(raw) if x]
    if isinstance(raw, (list, tuple)):
        return [str(x).strip() for x in raw if str(x).strip()]
    return []


def _normalize(row: Dict) -> Optional[Dict]:
    name = str((row or {}).get("name") or (row or {}).get("分类") or "").strip()
    if not name:
        return None
    return {
        "name": name[:24],
        "aliases": _clean_list(row.get("aliases") or row.get("别名"), 24),
        "fields": _clean_list(row.get("fields") or row.get("字段模板"), 12),
        "keywords": _clean_list(row.get("keywords") or row.get("初始关键词"), 24),
        "sources": _clean_list(row.get("sources") or row.get("建议信源"), 8),
        "description": str(row.get("description") or row.get("说明") or "").strip()[:120],
        "_path": _path_of(row),
        "_parent": str(row.get("parent") or row.get("上级分类") or "").strip(),
    }


def _resolve(rows: List[Dict]) -> List[Dict]:
    """把「路径」和「上级分类名」两种写法解成统一 path，并去重（后来者覆盖）。"""
    fixed: List[Dict] = []
    by_name: Dict[str, Dict] = {}
    by_id: Dict[str, Dict] = {}
    rest: List[Dict] = []

    def register(c: Dict) -> None:
        c["path"] = list(c["_path"])
        c["id"] = "/".join(c["path"])
        by_id[c["id"]] = c
        by_name.setdefault(c["name"], c)
        fixed.append(c)

    for c in rows:
        if c["_path"]:
            p = c["_path"]
            if p[-1] != c["name"]:
                p = p + [c["name"]]
            c["_path"] = p
            register(c)
        else:
            rest.append(c)

    # 上级分类可能本身还没落位：多轮解析，最多 6 层
    for _ in range(6):
        if not rest:
            break
        left = []
        progressed = False
        for c in rest:
            par = c["_parent"]
            if not par:
                c["_path"] = [c["name"]]
                register(c)
                progressed = True
                continue
            if "/" in par and par in by_id:
                c["_path"] = by_id[par]["path"] + [c["name"]]
            elif par in by_name:
                c["_path"] = by_name[par]["path"] + [c["name"]]
            elif _PATH_SEP.search(par):
                c["_path"] = [x for x in _PATH_SEP.split(par) if x] + [c["name"]]
            else:
                left.append(c)
                continue
            register(c)
            progressed = True
        rest = left
        if not progressed:
            break
    for c in rest:
        c["_path"] = ([c["_parent"]] if c["_parent"] else []) + [c["name"]]
        register(c)

    # 路径里出现、但没单独给行的中间层自动补空节点（板块 / 类别）
    # 否则「贸易/外贸/碳关税」会挂不到树上，前端第三层就点不出来
    have = {c["id"]: c for c in fixed}
    with_ph: List[Dict] = []
    for c in fixed:
        for i in range(1, len(c["path"])):
            pid = "/".join(c["path"][:i])
            if pid not in have:
                ph = {"name": c["path"][i - 1], "aliases": [], "fields": [],
                      "keywords": [], "sources": [], "description": "",
                      "path": list(c["path"][:i]), "id": pid,
                      "_path": list(c["path"][:i]), "_parent": ""}
                have[pid] = ph
                with_ph.append(ph)
        with_ph.append(c)
    fixed = with_ph

    # 同 id 去重：保留后出现的（新表覆盖旧表）
    order, keep = [], {}
    for c in fixed:
        if c["id"] not in keep:
            order.append(c["id"])
        keep[c["id"]] = c
    out = []
    for i, cid in enumerate(order):
        c = keep[cid]
        c["depth"] = len(c["path"]) - 1
        c["parent_id"] = "/".join(c["path"][:-1])
        c["children_ids"] = []
        c["order"] = i
        out.append(c)
    for c in out:
        if c["parent_id"] in keep:
            keep[c["parent_id"]]["children_ids"].append(c["id"])
    return out


def load(path: Optional[str] = None) -> List[Dict]:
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
        cats = _resolve([c for c in (_normalize(r) for r in (rows or [])) if c])
        _CACHE.update(path=p, mtime=mtime, cats=cats)
        return cats


def leaves() -> List[Dict]:
    return [c for c in load() if not c["children_ids"]]


def names() -> List[str]:
    return [c["name"] for c in load()]


def tree(path: Optional[str] = None) -> List[Dict]:
    """嵌套结构：每层 `n` 是这一支的节点数，父节点 keywords 可能为空。"""
    cats = load(path)
    nodes = {}
    for c in cats:
        nodes[c["id"]] = {"id": c["id"], "name": c["name"], "path": c["path"],
                          "aliases": c["aliases"], "fields": c["fields"],
                          "keywords": c["keywords"], "description": c["description"],
                          "children": [], "n": 1}
    roots = []
    for c in cats:
        n = nodes[c["id"]]
        par = nodes.get(c["parent_id"])
        if par:
            par["children"].append(n)
            par["n"] += 1
        else:
            roots.append(n)
    return roots


def _walk(node: Dict):
    yield node
    for ch in node.get("children") or []:
        yield from _walk(ch)


def match(text: str) -> Optional[Dict]:
    """文本里出现的节点名/别名，取最长那个；同长取更深的那枝。

    两个方向都要认：词条在需求句里（「国家线什么时候出」）和需求就是节点名的一段
    （打「补贴」要能找到「H4 补贴与人才政策」）。上一版只做了前者，所以输入
    分类名的一半反而什么都命中不了。
    """
    text = (text or "").strip()
    if not text:
        return None
    words = [w for w in _words(text) if len(w) >= 3]   # 两个字的词太泛（AI/广东），只认整词命中
    best, best_key = None, None
    for c in load():
        for key in [c["name"]] + c["aliases"]:
            if not key:
                continue
            pos = text.find(key)
            if pos >= 0:
                # 名字里直接含这个词的，优先于「只是某个词条叫这个」
                score = len(key) * 10 + c["depth"] + (2 if text in c["name"] else 0)
                if text == key:
                    # 整句就是这个名字/别名：往上游走——「考研」该落在「研究生入学考试」
                    # 这一层（并下级的初试/复试/分数线），而不是某一个环节叶子
                    score = 90 - c["depth"] * 2
            elif len(text) >= 2 and text in key:
                # 把「输入是节点名的一截」也算命中，但同长时让更贴合的（名字更短）赢
                score = len(text) * 10 + c["depth"] - min(9, len(key) - len(text))
                pos = 0
            else:
                # 需求句里的一段正好是节点名的一截：「跨境电商的支付」→ G8 跨境电商运营
                score, pos = 0, 0
                for w in words:
                    i = text.find(w)
                    if w in key and i >= 0:
                        score = len(w) * 10 + c["depth"] - min(9, len(key) - len(w))
                        pos = i
                        break
                if not score:
                    continue
            # 同分看位置：句子开头那个词通常是主语（「考研什么时候报名」认考研，不认报名）
            if best_key is None or (score, -pos) > best_key:
                best, best_key = c, (score, -pos)
    if best:
        return best

    # 最后一层：中文不分词时「跨境出口」在库里找不到整词，就用相邻两字去碰节点名
    grams = {text[i:i + 2] for i in range(len(text) - 1)
             if text[i:i + 2].strip() == text[i:i + 2]}
    for c in load():
        for key in [c["name"]] + c["aliases"]:
            if len(key) < 3:
                continue
            for g in grams:
                if g in key:
                    return c
    return None


def _descendant_words(node: Dict) -> List[str]:
    """父节点（板块/类别）没词表时并下级：只要下级的**词条**，不要把子类名当检索词
    （「B1 招聘渠道」拿去搜，返回的全是没人要的页）。"""
    out: List[str] = []
    for x in _walk(node):
        if x is node:
            continue
        for k in x.get("keywords") or []:
            if k and k not in out:
                out.append(k)
    return out


_LEAD = "找要查想看搜获取了解咨询问请帮给做我你他她它们先再还也都能该下"


def _words(text: str) -> List[str]:
    """拆词兜底：先剥掉口语壳（找/要/什么/的），剩下的 2–8 字才算检索词。"""
    out = []
    for w in _SPLIT.split(text or ""):
        w = w.strip().lstrip(_LEAD).rstrip("要什么了吗呢")
        if not (2 <= len(w) <= 8) or w in out:
            continue
        if w.endswith(("了", "吗", "呢")) or any(f in w for f in _FILLER):
            continue
        out.append(w)
    return out


def expand(text: str, limit: int = 12) -> Dict:
    """一句需求/一个分类词 → 关键词表；返回命中节点与路径，前端才能说清来源。"""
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
        # 需求里点到的词排前面（「计算机等级考试报名」先给这个词，再给同环节的兄弟词）
        for k in sorted(cat["keywords"], key=lambda x: 0 if x in text else 1):
            push(k)
        if not cat["keywords"]:
            # 父节点：并下级的词，别让「外贸」这种一级词点下去是空的
            node = _find_node(cat["id"])
            for k in (_descendant_words(node) if node else []):
                push(k)
        for a in cat["aliases"]:
            push(a)
    else:
        for w in words[:3]:
            for t in _TAIL[:6]:
                push(w + t)
        for t in ("截止时间", "报名入口", "结果公示"):
            push(t)
    # 整句只有当它本身像个检索词时才收（「考研」收，「报关单填错怎么办」不收）
    if text and len(text) <= 8 and not re.search(
            r"(怎么办|什么|哪些|怎么|如何|是否|多少|哪个|哪些|吗|呢|求助|请问)", text):
        push(text)
    return {"keywords": kws[:limit], "category": cat["name"] if cat else "",
            "path": cat["path"] if cat else [], "id": cat["id"] if cat else "",
            "source": "dict" if cat else "split"}


def _find_node(cid: str) -> Optional[Dict]:
    for root in tree():
        for n in _walk(root):
            if n["id"] == cid:
                return n
    return None


# ---------------------------------------------------------------- 导入
_CSV_COLS = {"path": ("分类路径", "路径", "path"),
             "name": ("分类", "领域名", "name", "模板"),
             "parent": ("上级分类", "parent"),
             "aliases": ("别名", "aliases"),
             "fields": ("字段模板", "fields"),
             "keywords": ("初始关键词", "keywords", "关键词"),
             "sources": ("建议信源", "sources"),
             "description": ("说明", "description", "描述")}


def read_table(path: str) -> List[Dict]:
    """CSV / JSON 都吃。层级用「分类路径」（板块/类别/细分）或「上级分类 + 分类」。"""
    if path.lower().endswith(".json"):
        with open(path, encoding="utf-8") as f:
            raw = json.load(f)
        rows = raw.get("categories") if isinstance(raw, dict) else raw
        return _resolve([c for c in (_normalize(r) for r in (rows or [])) if c])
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
    return _resolve(rows)


def _strip(c: Dict) -> Dict:
    return {k: c[k] for k in ("name", "aliases", "fields", "keywords", "sources",
                              "description", "path")}


def save(cats: List[Dict], path: Optional[str] = None) -> str:
    p = path or data_file()
    os.makedirs(os.path.dirname(p), exist_ok=True)
    payload = {"_note": "由 python -m anlangen.catalog --import 生成；改完即时生效（按 mtime 重载）。",
               "version": 2,
               "categories": [dict(_strip(c), path=c["path"]) for c in cats]}
    with open(p, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)
    with _LOCK:
        _CACHE.update(path="", mtime=None, cats=[])
    return p


def merge(old: List[Dict], new: List[Dict]) -> List[Dict]:
    """按路径覆盖：新表为准，旧表里新表没有的保留（导入不该删掉别人加的分类）。"""
    by = {c["id"]: c for c in old}
    order = [c["id"] for c in old]
    for c in new:
        if c["id"] not in by:
            order.append(c["id"])
        by[c["id"]] = c
    return [by[i] for i in order]


def _main(argv: List[str]) -> int:
    if not argv or argv[0] in ("-l", "--list", "-t", "--tree"):
        roots = tree()
        total = [0]

        def show(n: Dict, d: int) -> None:
            total[0] += 1
            print("%s%s%s  %s" % ("  " * d, "└ " if d else "", n["name"],
                                  ("%d 词" % len(n["keywords"])) if n["keywords"] else
                                  ("%d 项" % n["n"])))
            for ch in n["children"]:
                show(ch, d + 1)
        for r in roots:
            show(r, 0)
        print("共 %d 个节点 · 叶子 %d · %s" % (total[0], len(leaves()), data_file()))
        return 0
    if argv[0] in ("-i", "--import") and len(argv) > 1:
        new = read_table(argv[1])
        if not new:
            print("没读到分类：表头至少要有 分类（或 分类路径）与 初始关键词")
            return 1
        # --replace：整表替换（用户给的就是完整分类表时用，别跟出厂样例混着）
        out = save(new if "--replace" in argv else merge(load(), new))
        print("导入 %d 条 · %s · 现有 %d 条 · %s"
              % (len(new), "整表替换" if "--replace" in argv else "按路径合并",
                 len(load(out)), out))
        return 0
    print(__doc__)
    return 0


if __name__ == "__main__":
    sys.exit(_main(sys.argv[1:]))
