"""一期抽取规则：确定性、可回溯、零联网。

每条规则 = 规则 id + 字段 + 正则。命中后：
  value = 原文 [start:end] 的**原样切片**（不是模型 rewrite 出来的字）；
  start/end = 字符偏移，前端点击字段即可高亮原文那一句；
  status = auto（强规则 conf>=0.90，直接可用）/ review（弱规则，待人工确认）。
"""
from __future__ import annotations

import re
from decimal import Decimal, InvalidOperation
from typing import Dict, List, Optional

ENGINE = "brain-rules/1.0"
AUTO_MIN = 0.90

_DATE = (r"(?P<v>20\d{2}\s*年\s*\d{1,2}\s*月\s*\d{1,2}\s*日"
         r"(?:[ \t]*\d{1,2}[ \t]*(?:时|点|[:：])[ \t]*\d{1,2}[ \t]*分?)?)")
_AMT = r"(?P<v>[0-9][0-9,，]*(?:\.[0-9]+)?\s*(?:亿元|万元|元))"


def _compact(v: str) -> str:
    return re.sub(r"\s+", "", v).replace("－", "-").replace("—", "-")


def _dt_norm(v: str) -> str:
    m = re.search(r"(20\d{2})\s*年\s*(\d{1,2})\s*月\s*(\d{1,2})\s*日"
                  r"(?:[ \t]*(\d{1,2})[ \t]*(?:时|点|[:：])[ \t]*(\d{1,2})[ \t]*分?)?", v)
    if not m:
        return _compact(v)
    y, mo, d, h, mi = m.groups()
    out = "%s-%02d-%02d" % (y, int(mo), int(d))
    if h is not None:
        out += " %02d:%02d" % (int(h), int(mi or 0))
    return out


def _amount_norm(v: str) -> str:
    m = re.match(r"([0-9][0-9,，]*(?:\.[0-9]+)?)\s*(亿元|万元|元)", v.strip())
    if not m:
        return _compact(v)
    try:
        num = Decimal(m.group(1).replace(",", "").replace("，", ""))
    except InvalidOperation:
        return _compact(v)
    factor = {"亿元": Decimal(100000000), "万元": Decimal(10000), "元": Decimal(1)}[m.group(2)]
    q = (num * factor).quantize(Decimal("0.01"))
    s = format(q, "f").rstrip("0").rstrip(".")
    return s + " 元"


def _plain(v: str) -> str:
    return v.strip()


# (rule_id, field, label, pattern, conf, normer, flags)
# flags: "M" 多行 ^$；"FIRST" 只取第一条命中；"I" 忽略大小写
RULES = [
    # ---- 文号 / 编号 ----
    ("doc_no:gg_year", "doc_no", "公告文号",
     r"公\s*告\s*\n\s*(?P<v>20\d{2}\s*年\s*第\s*\d+\s*号)", 0.96, _compact, ""),
    ("doc_no:gg_colon", "doc_no", "公告编号",
     r"(?:公\s*告\s*编\s*号|编\s*号)\s*[:：]\s*(?P<v>(?:临\s*)?20\d{2}\s*[-－—]\s*\d{2,4})",
     0.96, _compact, ""),
    ("no:project", "project_no", "项目编号",
     r"(?:项目编号|采购计划编号|招标编号)\s*[:：]?\s*"
     r"(?P<v>[A-Za-z0-9][A-Za-z0-9\-\(\)（）\[\]]{3,40})", 0.95, _plain, ""),
    ("stock:code", "stock_code", "证券代码",
     r"证券代码\s*[:：]\s*(?P<v>\d{6})", 0.96, _plain, ""),
    ("stock:abbr", "stock_abbr", "证券简称",
     r"证券简称\s*[:：]\s*(?P<v>[\u4e00-\u9fa5A-Za-z*]{2,12})", 0.93, _plain, ""),

    # ---- 主体 / 落款 ----
    ("issuer:gov_header", "issuer", "发文机关",
     r"\A\s*(?:—\s*\d+\s*—\s*\n\s*)?(?P<v>中华人民共和国[\u4e00-\u9fa5]{2,20}?)\s*\n\s*公\s*告",
     0.96, _plain, ""),
    ("issuer:company_line", "issuer", "主体单位",
     r"^(?!(?:.*(?:地点|名称|地址|联系人)))"
     r"(?P<v>[\u4e00-\u9fa5]{4,24}?(?:股份有限公司|有限责任公司|有限公司))\s*$",
     0.90, _plain, "MFIRST"),
    ("sign:org", "sign_org", "落款单位",
     r"特\s*此\s*公\s*告\s*[。.]?\s*\n\s*"
     r"(?P<v>[\u4e00-\u9fa5A-Za-z0-9（）()]{2,40})\s*\n\s*20\d{2}\s*年",
     0.93, _plain, ""),
    ("sign:date", "sign_date", "落款日期",
     r"特\s*此\s*公\s*告\s*[。.]?\s*\n\s*[\u4e00-\u9fa5A-Za-z0-9（）()]{2,40}\s*\n\s*"
     + _DATE, 0.96, _dt_norm, "FIRST"),
    ("org:buyer", "buyer", "采购单位",
     r"(?:采购单位(?!地址|联系方式)|采购人名称|采购人信息\s*\n\s*名\s*称)"
     r"\s*[:：\n]?\s*(?P<v>[\u4e00-\u9fa5A-Za-z0-9（）()]{2,40})",
     0.85, _plain, ""),

    # ---- 时间 ----
    ("time:publish", "publish_time", "发布时间",
     r"(?:公告时间|发布时间|发布日期)\s*[:：\n]?\s*" + _DATE, 0.93, _dt_norm, "FIRST"),
    ("time:effective", "effective_time", "起算时间（自…起）",
     r"自\s*" + _DATE + r"\s*起", 0.86, _dt_norm, ""),
    ("time:deadline", "deadline", "截止时间",
     r"(?:提交投标文件截止时间|递交投标文件截止时间|投标截止时间|响应文件提交截止时间|"
     r"报名截止时间|截止时间|截止日期)\s*[:：]?\s*" + _DATE, 0.95, _dt_norm, ""),
    ("time:bid_open", "bid_open_time", "开标时间",
     r"开标时间\s*[:：]?\s*" + _DATE, 0.90, _dt_norm, "FIRST"),

    # ---- 金额 ----
    ("amt:budget", "budget", "预算金额",
     r"预算金额[^\d￥¥]{0,12}[￥¥]?\s*" + _AMT, 0.95, _amount_norm, ""),
    ("amt:price_cap", "price_cap", "最高限价",
     r"最高限价(?:（如有）)?[^\d￥¥]{0,15}[￥¥]?\s*" + _AMT, 0.93, _amount_norm, ""),
    ("amt:investment", "investment_amount", "投资金额",
     r"投资金额[^\d]{0,120}?" + _AMT, 0.88, _amount_norm, ""),
    ("amt:contract", "contract_amount", "合同金额",
     r"合同金额[^\d￥¥]{0,20}[￥¥]?\s*" + _AMT, 0.90, _amount_norm, ""),
]

_COMPILED = []
for _rid, _field, _label, _pat, _conf, _normer, _flags in RULES:
    _f = re.M if "M" in _flags else 0
    if "I" in _flags:
        _f |= re.I
    _COMPILED.append({
        "id": _rid, "field": _field, "label": _label,
        "rx": re.compile(_pat, _f), "conf": _conf, "normer": _normer,
        "first": "FIRST" in _flags,
    })


def _snippet(text: str, start: int, end: int, pad: int = 24) -> str:
    a = max(0, start - pad)
    b = min(len(text), end + pad)
    return re.sub(r"\s+", " ", text[a:b]).strip()


def extract(text: str) -> Dict:
    """对一段正文做确定性抽取。不联网、不调模型、不改写原文。"""
    text = text or ""
    hits: List[Dict] = []
    fired: List[str] = []
    for r in _COMPILED:
        n = 0
        for m in r["rx"].finditer(text):
            try:
                start, end = m.span("v")
            except IndexError:
                continue
            if start < 0 or end <= start:
                continue
            raw = text[start:end]
            norm = r["normer"](raw)
            hits.append({
                "field": r["field"], "label": r["label"],
                "value": raw, "norm": norm,
                "start": start, "end": end,
                "snippet": _snippet(text, start, end),
                "rule_id": r["id"], "conf": r["conf"],
                "status": "auto" if r["conf"] >= AUTO_MIN else "review",
            })
            n += 1
            if r["first"]:
                break
        if n:
            fired.append(r["id"])

    # 同字段同值去重（保留最先出现的原文位置）；同字段不同值标冲突、都转待核。
    hits.sort(key=lambda h: (h["start"], -h["conf"]))
    kept: List[Dict] = []
    seen = set()
    by_field: Dict[str, List[Dict]] = {}
    for h in hits:
        k = (h["field"], h["norm"])
        if k in seen:
            continue
        seen.add(k)
        kept.append(h)
        by_field.setdefault(h["field"], []).append(h)

    conflicts: List[Dict] = []
    for field, arr in by_field.items():
        if len(arr) > 1:
            conflicts.append({
                "field": field, "label": arr[0]["label"],
                "values": [{"value": h["value"], "norm": h["norm"],
                            "start": h["start"], "end": h["end"],
                            "rule_id": h["rule_id"]} for h in arr],
                "why": "同一字段出现多个不同值，规则不替人拍板",
            })
            for h in arr:
                h["status"] = "review"

    kept.sort(key=lambda h: (h["start"], h["field"]))
    auto = sum(1 for h in kept if h["status"] == "auto")
    return {
        "ok": True, "engine": ENGINE,
        "uses_llm": False, "egress": "none",
        "chars": len(text),
        "fields": kept,
        "conflicts": conflicts,
        "stats": {"total": len(kept), "auto": auto,
                  "review": len(kept) - auto,
                  "rules_fired": sorted(set(fired))},
    }
