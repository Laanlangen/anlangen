"""二期「会成长」：版式记忆 + 词典/锚点自动归纳（纯本地标准库，不调模型）。

- 版式记忆：把正文结构归一成骨架（数字→#、小写、按行），新文档来用时与
  本企业已有版式比相似度（difflib），同版式再出现直接知道「见过了」。
- 词典/模板归纳：人工确认或更正一条字段时，自动记录它左右各 10 个字的锚点
  和值类型（日期/金额/百分比/文本），下次遇到同样锚点直接按这条企业自己的
  模板抽出来（见 `apply_learned`）。确认满 3 次从「待核」升级为「自动通过」。
- 全部按 org 隔离：模板、版式只存在本企业独立 sqlite 中，不跨企业共享。
"""
from __future__ import annotations

import difflib
import hashlib
import re
from typing import Dict, List, Optional

from . import store
from . import rules as _rules
from . import trade as _trade

_PAD = 10
_LAYOUT_MIN = 0.72
PASSIVE_W = 0.5  # 「采用」弱确认权重：显式确认=1.0，采用一次=0.5，满分 3 升自动


def effective(confirms: int, passive: int = 0) -> float:
    return float(confirms or 0) + PASSIVE_W * float(passive or 0)


def is_active(confirms: int, passive: int, rejections: int) -> bool:
    sc = effective(confirms, passive)
    return sc > float(rejections or 0) and sc >= 1.0


def is_promoted(confirms: int, passive: int, rejections: int) -> bool:
    return effective(confirms, passive) >= 3.0 and float(confirms or 0) > float(rejections or 0)


def promote_score(confirms: int, passive: int) -> float:
    return round(effective(confirms, passive), 2)


def _now() -> str:
    return store._now()


def skeleton(text: str) -> str:
    """版式骨架：小写、数字统一成 #、压缩空白、去空行，最多留 4000 字符。"""
    lines = []
    for ln in (text or "").splitlines():
        s = ln.strip().lower()
        if not s:
            continue
        s = re.sub(r"\d+", "#", s)
        s = re.sub(r"\s+", " ", s)
        lines.append(s)
    return "\n".join(lines)[:4000]


def layout_fp(text: str) -> str:
    return hashlib.sha1(skeleton(text).encode("utf-8")).hexdigest()[:16]


def observe_layout(org: str, doc_id: int, text: str, title: str = "") -> Dict:
    """登记/匹配本企业版式。相同（相似度>=0.72）则计数 +1，否则新建一条。"""
    sk = skeleton(text)
    if not sk:
        return {"ok": False, "error": "正文为空"}
    now = _now()
    with store._conn(org) as c:
        rows = c.execute("SELECT id, fp, skeleton, docs FROM layouts ORDER BY id DESC LIMIT 200").fetchall()
        best = None
        for r in rows:
            ratio = difflib.SequenceMatcher(None, sk, r["skeleton"]).ratio()
            if best is None or ratio > best[0]:
                best = (ratio, r)
        if best and best[0] >= _LAYOUT_MIN:
            ratio, r = best
            c.execute("UPDATE layouts SET docs=docs+1, seen_at=? WHERE id=?", (now, int(r["id"])))
            out = {"matched": True, "layout_id": int(r["id"]), "fp": r["fp"],
                   "similarity": round(ratio, 3), "seen": int(r["docs"]) + 1}
        else:
            fp = layout_fp(text)
            cur = c.execute(
                "INSERT INTO layouts(fp,skeleton,title,docs,created_at,seen_at) "
                "VALUES(?,?,?,?,?,?)", (fp, sk, (title or "")[:120], 1, now, now))
            out = {"matched": False, "layout_id": int(cur.lastrowid), "fp": fp,
                   "similarity": round(best[0], 3) if best else 0.0, "seen": 1}
        c.commit()
    out["ok"] = True
    return out


def layouts(org: str, limit: int = 20) -> List[Dict]:
    with store._conn(org) as c:
        rows = c.execute("SELECT id, fp, title, docs, created_at, seen_at FROM layouts "
                         "ORDER BY docs DESC, id DESC LIMIT ?", (int(limit),)).fetchall()
    return [store._row(r) for r in rows]


def _kind(value: str) -> str:
    v = (value or "").strip()
    if re.search(r"\d{4}\s*年|\d{4}[-/.]\d{1,2}[-/.]\d{1,2}", v) and len(v) <= 40:
        return "date"
    if re.search(r"[¥￥$]|元|美元|USD|EUR|HKD", v) and re.search(r"\d", v):
        return "amount"
    if re.search(r"\d+(?:\.\d+)?\s*%", v):
        return "percent"
    return "text"


_VALUE_PAT = {
    "date": (r"\d{4}\s*年\s*\d{1,2}\s*月\s*\d{1,2}\s*日"
             r"(?:[ \t]*\d{1,2}[ \t]*(?:时|点|[:：])[ \t]*\d{1,2}[ \t]*分?)?"
             r"|\d{4}\s*年\s*\d{1,2}\s*月|\d{4}[-/.]\d{1,2}[-/.]\d{1,2}"),
    "amount": (r"[¥￥$]?[ \t]*\d[\d,，]*(?:\.\d+)?[ \t]*(?:亿元|万元|元|美元|USD|EUR|HKD)?"
               r"|\d[\d,，]*(?:\.\d+)?[ \t]*(?:亿元|万元|元|美元)"),
    "percent": r"\d+(?:\.\d+)?[ \t]*%",
    "text": r"[^\s，。；;：:]{1,24}",
}

# 文本类学习值不能是这些「另一个标签」开头：防止左锚点过短（如「采购单位」）
# 把同行后面的「采购单位地址…」「采购单位联系方式…」误当成同一个字段的值。
_LABEL_PREFIXES = ("地址", "地 址", "电话", "联系电话", "联系方式", "联系人", "邮编",
                   "邮箱", "传真", "开户", "账号", "税号", "网址", "名称", "单位名称",
                   "日期", "时间", "金额", "备注", "行政区域", "公告时间")


def _context(text: str, start: int, end: int):
    ls = text.rfind("\n", 0, start) + 1
    left = text[max(ls, start - _PAD):start]
    le = text.find("\n", end)
    le = len(text) if le < 0 else le
    right = text[end:min(le, end + _PAD)]
    return left, right


def learn_from_review(org: str, doc_id: int, row: Dict, action: str, value: str) -> Dict:
    """人工确认/更正/驳回后自动归纳锚点模板（只进本企业 sqlite）。

    - confirm：按被确认的原文位置 +1 显式确认；
    - correct：更正后的值若能在原文定位，按**新值**位置归纳正确锚点，同时给原错模板记一次
      否决（改错即停用错模板，不用人再去点驳回）；更正值不在原文则只存样本，不污染模板；
    - reject：原模板否决 +1。
    """
    start, end = int(row.get("start") or 0), int(row.get("end") or 0)
    if end <= start:
        return {"ok": False, "error": "缺少原文偏移"}
    with store._conn(org) as c:
        d = c.execute("SELECT text FROM docs WHERE id=?", (int(doc_id),)).fetchone()
    if not d:
        return {"ok": False, "error": "没有这份文档"}
    text = d["text"] or ""
    if end > len(text):
        return {"ok": False, "error": "偏移越界"}
    field = row.get("field") or ""
    now = _now()
    if action == "reject":
        with store._conn(org) as c:
            c.execute("UPDATE templates SET rejections=rejections+1, updated_at=? "
                      "WHERE field=? AND left_ctx=? AND right_ctx=?",
                      (now, field, _context(text, start, end)[0], _context(text, start, end)[1]))
            c.commit()
        return {"ok": True, "action": "reject", "learned": False}

    if action == "correct":
        val = (value or "").strip()
        if not val:
            return {"ok": True, "action": "correct", "learned": False, "note": "没有更正后的值"}
        pos = text.find(val)
        # 原错模板若来自学习模板：改错即否决它（降权停用），避免下次再错
        rid = str(row.get("rule_id") or "")
        if rid.startswith("learned:tpl_"):
            try:
                tid = int(rid.split("_")[-1])
                with store._conn(org) as c:
                    c.execute("UPDATE templates SET rejections=rejections+1, updated_at=? WHERE id=?",
                              (now, tid))
                    c.execute("UPDATE templates SET confirms=rejections WHERE id=? AND confirms>=rejections",
                              (tid,))
                    c.commit()
            except ValueError:
                pass
        if pos < 0:
            return {"ok": True, "action": "correct", "learned": False,
                    "note": "更正后的值不在原文，未归纳锚点（复核样本已保存）"}
        start, end = pos, pos + len(val)
        value = val
    left, right = _context(text, start, end)
    kind = _kind(value or row.get("value") or "")
    label = row.get("label") or field
    sample = (value or row.get("value") or "")[:80]
    with store._conn(org) as c:
        c.execute(
            "INSERT INTO templates(field,label,left_ctx,right_ctx,kind,hits,confirms,"
            "rejections,passive,sample,created_at,updated_at) VALUES(?,?,?,?,?,1,1,0,0,?,?,?) "
            "ON CONFLICT(field,left_ctx,right_ctx) DO UPDATE SET "
            "confirms=confirms+1, hits=hits+1, kind=excluded.kind, label=excluded.label, "
            "sample=excluded.sample, updated_at=excluded.updated_at",
            (field, label, left, right, kind, sample, now, now))
        r = c.execute("SELECT id, confirms, rejections, passive FROM templates WHERE field=? AND left_ctx=? "
                      "AND right_ctx=?", (field, left, right)).fetchone()
        c.commit()
    return {"ok": True, "action": action, "learned": True, "template_id": int(r["id"]),
            "confirms": int(r["confirms"]), "passive": int(r["passive"]), "kind": kind,
            "promote_to_auto": is_promoted(r["confirms"], r["passive"], r["rejections"])}


def lexicon(org: str, limit: int = 50) -> Dict:
    with store._conn(org) as c:
        rows = c.execute(
            "SELECT id, field, label, left_ctx, right_ctx, kind, hits, confirms, rejections, "
            "passive, sample, updated_at FROM templates "
            "ORDER BY (confirms + ? * passive) DESC, id DESC LIMIT ?",
            (PASSIVE_W, int(limit))).fetchall()
    out = []
    for r in rows:
        x = store._row(r)
        x["effective"] = effective(x["confirms"], x.get("passive", 0))
        x["promoted"] = is_promoted(x["confirms"], x.get("passive", 0), x["rejections"])
        out.append(x)
    return {"ok": True, "count": len(out), "templates": out}


def _recompute(res: Dict, extra: List[Dict]) -> Dict:
    hits = list(res.get("fields") or []) + extra
    hits.sort(key=lambda h: (h["start"], -h["conf"]))
    kept: List[Dict] = []
    seen = set()
    by_field: Dict[str, List[Dict]] = {}
    for h in hits:
        if any(not (h["end"] <= k["start"] or h["start"] >= k["end"]) for k in kept):
            continue
        k = (h["field"], h["norm"])
        if k in seen:
            continue
        seen.add(k)
        kept.append(h)
        by_field.setdefault(h["field"], []).append(h)
    conflicts: List[Dict] = []
    for field, arr in by_field.items():
        if len(arr) > 1:
            conflicts.append({"field": field, "label": arr[0]["label"],
                              "values": [{"value": h["value"], "norm": h["norm"],
                                          "start": h["start"], "end": h["end"],
                                          "rule_id": h["rule_id"]} for h in arr],
                              "why": "同一字段出现多个不同值，规则不替人拍板"})
            for h in arr:
                h["status"] = "review"
    kept.sort(key=lambda h: (h["start"], h["field"]))
    auto = sum(1 for h in kept if h["status"] == "auto")
    res = dict(res)
    res["fields"] = kept
    res["conflicts"] = conflicts
    res["stats"] = {"total": len(kept), "auto": auto, "review": len(kept) - auto,
                    "rules_fired": sorted({h["rule_id"] for h in kept})}
    return res


def apply_learned(org: str, text: str, res: Dict) -> Dict:
    """把本企业已学到的锚点模板应用到新正文上，产出 `learned:*` 字段。"""
    text = text or ""
    with store._conn(org) as c:
        rows = c.execute(
            "SELECT id, field, label, left_ctx, right_ctx, kind, confirms, rejections, passive "
            "FROM templates ORDER BY (confirms + ? * passive) DESC", (PASSIVE_W,)
        ).fetchall()
    if not rows:
        res["learned"] = {"used": [], "added": 0, "upgraded": []}
        return res
    existing = res.get("fields") or []
    # 同字段若本来就有多个不同值（冲突），不借模板把冲突项自动拍板
    _fcnt: Dict[str, int] = {}
    for h in existing:
        _fcnt[h["field"]] = _fcnt.get(h["field"], 0) + 1
    extra: List[Dict] = []
    upgraded: List[Dict] = []
    used: List[int] = []
    for t in rows:
        if not is_active(t["confirms"], t["passive"], t["rejections"]):
            continue
        left, right, kind = t["left_ctx"] or "", t["right_ctx"] or "", t["kind"] or "text"
        if len(left) + len(right) < 2:
            continue
        vp = _VALUE_PAT.get(kind, _VALUE_PAT["text"])
        try:
            rx = re.compile(re.escape(left) + r"(?P<v>" + vp + r")" + re.escape(right))
        except re.error:
            continue
        found_any = False
        for m in rx.finditer(text):
            s, e = m.span("v")
            while e > s and text[e - 1] in " \t":
                e -= 1
            if e <= s:
                continue
            val = text[s:e]
            if kind == "text" and val.strip().startswith(_LABEL_PREFIXES):
                continue
            # 与已有字段重叠的通常跳过（不抢规则/外贸字段的位置）；
            # 但已升级为本企业自动模板的同一字段、且位置/值完全一致时，
            # 把规则标「待核」的那条按本企业经验升级为「自动」（冲突字段除外）。
            overlaps = [h for h in existing + extra if not (e <= h["start"] or s >= h["end"])]
            if overlaps:
                if is_promoted(t["confirms"], t["passive"], t["rejections"]):
                    for h in overlaps:
                        if (h.get("field") == t["field"] and h["start"] == s and h["end"] == e
                                and h.get("status") == "review"
                                and not str(h.get("rule_id") or "").startswith("learned:")
                                and _fcnt.get(t["field"], 0) == 1):
                            h["status"] = "auto"
                            h["conf"] = max(float(h.get("conf") or 0), 0.93)
                            upgraded.append({"field": h["field"], "value": h["value"],
                                             "template_id": int(t["id"])})
                continue
            raw_norm = re.sub(r"\s+", "", val)
            if kind == "amount":
                norm = _rules._amount_norm(val) if re.search(r"元", val) else _trade._money(val)
            elif kind == "date":
                norm = _rules._dt_norm(val)
            else:
                norm = raw_norm
            if any(h["field"] == t["field"] and h["norm"] == norm for h in existing + extra):
                continue
            promote = is_promoted(t["confirms"], t["passive"], t["rejections"])
            extra.append({
                "field": t["field"], "label": "学习·" + (t["label"] or t["field"]),
                "value": val, "norm": norm, "start": s, "end": e,
                "snippet": _rules._snippet(text, s, e),
                "rule_id": "learned:tpl_%d" % int(t["id"]),
                "conf": (0.93 if int(t["confirms"]) >= 3 else 0.90) if promote else 0.84,
                "status": "auto" if promote else "review",
            })
            found_any = True
        if found_any:
            used.append(int(t["id"]))
    if not extra:
        res["learned"] = {"used": used, "added": 0, "upgraded": upgraded}
        return res
    res = _recompute(res, extra)
    res["learned"] = {"used": used, "added": len(extra), "upgraded": upgraded}
    return res


def teach(org: str, doc_id: int, field: str, label: str, value: str = "",
          start: Optional[int] = None, end: Optional[int] = None) -> Dict:
    """人工高亮一段文字并命名一个新要素：归纳锚点模板，下份同类文件自动抽出来。

    这是「人认领重要性、机器负责定位与归纳」的入口：不需要会写正则。
    同一字段+锚点被教 3 次后，后续自动命中升级为 auto。
    """
    field = (field or "").strip()
    if not field:
        return {"ok": False, "error": "需要 field（字段英文标识，如 warranty）"}
    with store._conn(org) as c:
        d = c.execute("SELECT text FROM docs WHERE id=?", (int(doc_id),)).fetchone()
    if not d:
        return {"ok": False, "error": "没有这份文档（或不属于本企业）"}
    text = d["text"] or ""
    val = (value or "").strip()
    if start is None or end is None:
        if not val:
            return {"ok": False, "error": "需要 value 或 start/end"}
        pos = text.find(val)
        if pos < 0:
            return {"ok": False, "error": "正文里找不到这个 value"}
        start, end = pos, pos + len(val)
    start, end = int(start), int(end)
    if not (0 <= start < end <= len(text)):
        return {"ok": False, "error": "start/end 越界"}
    raw = text[start:end]
    left, right = _context(text, start, end)
    kind = _kind(val or raw)
    now = _now()
    with store._conn(org) as c:
        c.execute(
            "INSERT INTO templates(field,label,left_ctx,right_ctx,kind,hits,confirms,"
            "rejections,sample,created_at,updated_at) VALUES(?,?,?,?,?,1,1,0,?,?,?) "
            "ON CONFLICT(field,left_ctx,right_ctx) DO UPDATE SET "
            "confirms=confirms+1, hits=hits+1, kind=excluded.kind, label=excluded.label, "
            "sample=excluded.sample, updated_at=excluded.updated_at",
            (field, (label or field).strip(), left, right, kind, raw[:80], now, now))
        r = c.execute("SELECT id, confirms, rejections FROM templates WHERE field=? AND left_ctx=? "
                      "AND right_ctx=?", (field, left, right)).fetchone()
        c.commit()
    return {"ok": True, "template_id": int(r["id"]), "field": field,
            "label": label or field, "left_ctx": left, "right_ctx": right, "kind": kind,
            "confirms": int(r["confirms"]), "promote_to_auto": int(r["confirms"]) >= 3}


def reject_field(org: str, doc_id: int, extraction_id: int, by_tid: str = "",
                 by_label: str = "") -> Dict:
    """撤掉一条被学错/不再适用的模板（人工否决，模板降权；只影响本企业）。"""
    with store._conn(org) as c:
        x = c.execute("SELECT * FROM extractions WHERE id=? AND doc_id=?",
                      (int(extraction_id), int(doc_id))).fetchone()
    if not x:
        return {"ok": False, "error": "没有这条抽取结果"}
    rid = x["rule_id"] or ""
    if not rid.startswith("learned:tpl_"):
        return {"ok": False, "error": "这条不是学习模板命中，请走 review reject"}
    try:
        tid = int(rid.split("_")[-1])
    except ValueError:
        return {"ok": False, "error": "模板 id 解析失败"}
    with store._conn(org) as c:
        c.execute("UPDATE templates SET rejections=rejections+1, updated_at=? WHERE id=?",
                  (_now(), tid))
        c.execute("UPDATE templates SET confirms=rejections WHERE id=? AND confirms>=rejections",
                  (tid,))
        c.commit()
    return {"ok": True, "template_id": tid, "note": "该模板已停用（confirm 数回落到拒绝数）；再确认一次可重新启用"}
