"""外贸单证字段族：信用证（SWIFT MT700）、出口合同公告、进口设备招标公告。

和 rules.py 同一契约：每条命中都是原文 [start:end] 的原样切片 + 规则 id + 置信 + 状态，
不联网、不调大模型、不改写原文。与 rules.py 的通用字段合并后统一去重/冲突判定。
"""
from __future__ import annotations

import re
from typing import Dict, List

from . import rules as _rules

ENGINE = "brain-trade/1.0"


def _space(v: str) -> str:
    return re.sub(r"\s+", " ", (v or "").strip())


def _yymmdd(v: str) -> str:
    v = (v or "").strip()
    if re.fullmatch(r"\d{6}", v):
        return "20%s-%s-%s" % (v[:2], v[2:4], v[4:6])
    return v


def _money(v: str) -> str:
    m = re.match(r"([A-Z]{3})\s*([0-9][0-9,]*(?:\.[0-9]+)?)", (v or "").strip())
    if not m:
        return _space(v)
    cur, num = m.group(1), m.group(2).replace(",", "")
    try:
        n = float(num)
    except ValueError:
        return _space(v)
    return "%s %s" % (cur, format(n, ",.2f"))


def _ratio(v: str) -> str:
    m = re.match(r"(\d{1,2})\s*/\s*(\d{1,2})", (v or "").strip())
    return ("±%s%%" % m.group(1)) if m else _space(v)


_WORD = {
    "IRREVOCABLE": "不可撤销",
    "NOT ALLOWED": "不允许",
    "ALLOWED": "允许",
    "PERMITTED": "允许",
    "PROHIBITED": "禁止",
}


def _word(v: str) -> str:
    k = _space(v).upper()
    return _WORD.get(k, k)


def _expiry(v: str) -> str:
    v = _space(v)
    m = re.match(r"(\d{6})(.*)", v)
    if not m:
        return v
    return "%s · %s" % (_yymmdd(m.group(1)), m.group(2).strip(" ,"))


# (rule_id, field, label, pattern, conf, normer)
_LINE = r"[ \t]*\n[ \t]*"
RULES = [
    # ---------- 信用证 / SWIFT MT700（真实英文电文，中文标签） ----------
    ("lc:no", "lc_number", "信用证号",
     r"20/Documentary Credit Number" + _LINE + r"(?P<v>[A-Za-z0-9][A-Za-z0-9/\-]{4,24})",
     0.96, _space),
    ("lc:issue", "lc_issue_date", "开证日期",
     r"31C/Date of Issue" + _LINE + r"(?P<v>\d{6})(?=\s*\n)",
     0.93, _yymmdd),
    ("lc:form", "lc_form", "信用证形式",
     r"40A/Form of Documentary Credit" + _LINE + r"(?P<v>[A-Z][A-Z ]{2,30}?)(?=\s*\n)",
     0.93, _word),
    ("lc:rules", "lc_rules", "适用规则",
     r"40E/Applicable Rules" + _LINE + r"(?P<v>UCP[^\n]{0,24})",
     0.90, _space),
    ("lc:expiry", "lc_expiry", "效期与到期地",
     r"31D/Date and Place of Expiry" + _LINE + r"(?P<v>\d{6}[A-Z][A-Za-z0-9 ,\.]{2,40})",
     0.93, _expiry),
    ("lc:applicant", "lc_applicant", "开证申请人",
     r"50/Applicant" + _LINE + r"(?P<v>[^\n]{3,60}?)[ \t]*(?=\n)",
     0.93, _space),
    ("lc:beneficiary", "lc_beneficiary", "受益人",
     r"59/Beneficiary" + _LINE + r"(?P<v>[^\n]{3,60}?)[ \t]*(?=\n)",
     0.93, _space),
    ("lc:amount", "lc_amount", "信用证金额",
     r"32B/Currency Code, Amount" + _LINE + r"(?P<v>[A-Z]{3}\s?\d[\d,]*(?:\.\d+)?)",
     0.96, _money),
    ("lc:tolerance", "lc_tolerance", "金额浮动",
     r"39A/Percentage Credit Amount Tolerance" + _LINE + r"(?P<v>\d{1,2}/\d{1,2})",
     0.90, _ratio),
    ("lc:partial", "lc_partial", "分批装运",
     r"43P/Partial Shipments" + _LINE + r"(?P<v>[A-Z][A-Z ]{2,28}?)[ \t]*(?=\n)",
     0.93, _word),
    ("lc:transship", "lc_transship", "转运",
     r"43T/Transshipment" + _LINE + r"(?P<v>[A-Z][A-Z ]{2,28}?)[ \t]*(?=\n)",
     0.93, _word),
    ("lc:loading", "lc_loading", "装运港",
     r"44E/Port of Loading/Airport of Departure" + _LINE + r"(?P<v>[^\n]{2,60}?)[ \t]*(?=\n)",
     0.93, _space),
    ("lc:discharge", "lc_discharge", "目的港",
     r"44F/Port of Discharge/Airport of Destination" + _LINE + r"(?P<v>[^\n]{2,60}?)[ \t]*(?=\n)",
     0.93, _space),
    ("lc:shipment", "lc_shipment", "最迟装运日",
     r"44C/Latest Date of Shipment" + _LINE + r"(?P<v>\d{6})(?=\s*\n)",
     0.95, _yymmdd),
    ("lc:goods", "lc_goods", "货物描述 45A",
     r"45A/Description of Goods and/or Services" + _LINE + r"(?P<v>[\s\S]*?)(?=\n46A/)",
     0.92, _space),
    ("doc:invoice", "doc_invoice", "单据·商业发票",
     r"(?P<v>SIGNED COMMERCIAL INVOICE IN 1 ORIGINAL AND 2 COPIES)",
     0.93, _space),
    ("doc:bl", "doc_bl", "单据·海运提单",
     r"(?P<v>FULL SET OF ORIGINAL CLEAN ON BOARD MARINE BILL OF LADING)",
     0.93, _space),
    ("doc:quality", "doc_quality", "单据·质量证书",
     r"(?P<v>CERTIFICATE OF QUALITY IN 1 ORIGINAL AND\s?2 COPIES)",
     0.93, _space),
    ("doc:quantity", "doc_quantity", "单据·数量证书",
     r"(?P<v>CERTIFICATE OF QUANTITY IN 1 ORIGINAL AND 2 COPIES)",
     0.93, _space),
    ("doc:release", "doc_release", "单据·放货通知",
     r"(?P<v>SIGNED CARGO RELEASE NOTICE INDICATING CARGO RELEASE DATE)",
     0.93, _space),
    ("lc:moreless", "lc_moreless", "溢短装",
     r"(?P<v>5 PERCENT MORE OR LESS ARE ALLOWED ON BOTH CERDIT AMOUNT AND\s?QUANTITY)",
     0.90, _space),
    ("doc:loi", "doc_loi", "单据·赔付保证函 LOI",
     r"(?P<v>LETTER OF INDEMNITY)", 0.90, _space),
    ("lc:discrep_fee", "lc_discrep_fee", "不符点费",
     r"A FEE OF (?P<v>USD\s?75\.00)", 0.90, _money),
    ("lc:copy_fee", "lc_copy_fee", "缺副本费",
     r"A FEE FOR (?P<v>USD\s?10\.00)", 0.90, _money),
    ("lc:doc_lang", "lc_doc_lang", "单据语言",
     r"(?P<v>DOCUMENTS MUST BE ISSUED IN ENGLISH\.)", 0.90, _space),
    ("lc:ucp600", "lc_ucp600", "UCP 版本",
     r"THIS CREDIT IS SUBJECT\s*\n[ \t]*TO THE (?P<v>UCP 600)",
     0.90, _space),
    ("lc:charges", "lc_charges", "银行费用承担",
     r"71B/Charges" + _LINE + r"(?P<v>[\s\S]*?)(?=\n48/)",
     0.90, _space),
    ("lc:presentation", "lc_presentation", "交单期限 48",
     r"48/Period for Presentation" + _LINE + r"(?P<v>[\s\S]*?)(?=\n49/)",
     0.90, _space),
    ("lc:courier", "lc_courier", "寄单方式",
     r"(?P<v>DOCUMENTS SHOULD BE SENT BY COURIER SERVICE IN ONE LOT)",
     0.90, _space),

    # ---------- 中文出口合同 / 招标公告里的外贸条款 ----------
    ("trade:subject", "contract_subject", "合同标的",
     r"合同标的\s*[:：]\s*(?P<v>[^\n]{2,60}?)[ \t]*(?=\n|$)",
     0.93, _space),
    ("trade:amount", "contract_amount", "合同金额",
     r"合同金额\s*[:：][^0-9\n]{0,24}(?P<v>\d[\d\.]*\s*[-—~]\s*\d[\d\.]*\s*(?:亿|万)?美元|"
     r"\d[\d,\.]*\s*(?:亿|万)?美元)",
     0.93, _space),
    ("trade:currency", "pay_currency", "支付货币",
     r"支付货币\s*[:：]\s*采用(?P<v>[^\n，。]{1,10}?)支付",
     0.93, _space),
    ("trade:delivery", "order_delivery", "订单交期",
     r"订单交期\s*[:：]\s*(?P<v>[^\n。]{2,40}?)[ \t]*(?=\n|。|$)",
     0.92, _space),
    ("trade:dispute", "dispute", "争议解决",
     r"争议解决方式\s*[:：]\s*(?P<v>[^\n。]{2,50}?)[ \t]*(?=\n|。|$)",
     0.92, _space),
    ("trade:import_ok", "import_allowed", "进口产品投标",
     r"(?P<v>本项目允许进口产品进行投标)",
     0.90, lambda v: "允许进口"),
    ("trade:performance", "performance", "合同履行期限",
     r"合同履行期限\s*[:：]\s*(?P<v>[^\n。]{2,50}?)[ \t]*(?=\n|。|$)",
     0.92, _space),
]

_COMPILED = []
for _rid, _field, _label, _pat, _conf, _normer in RULES:
    _COMPILED.append({
        "id": _rid, "field": _field, "label": _label,
        "rx": re.compile(_pat), "conf": _conf, "normer": _normer,
    })


def extract_trade(text: str) -> List[Dict]:
    """只跑外贸字段族，返回命中列表（带 start/end 原文切片）。"""
    text = text or ""
    hits: List[Dict] = []
    for r in _COMPILED:
        for m in r["rx"].finditer(text):
            try:
                start, end = m.span("v")
            except IndexError:
                continue
            if start < 0 or end <= start:
                continue
            raw = text[start:end]
            hits.append({
                "field": r["field"], "label": r["label"],
                "value": raw, "norm": r["normer"](raw),
                "start": start, "end": end,
                "snippet": _rules._snippet(text, start, end),
                "rule_id": r["id"], "conf": r["conf"],
                "status": "auto" if r["conf"] >= _rules.AUTO_MIN else "review",
            })
    return hits


def extract(text: str) -> Dict:
    """通用字段（rules.py）+ 外贸字段族，合并去重、冲突转待核。"""
    text = text or ""
    base = _rules.extract(text)
    hits = list(base["fields"]) + extract_trade(text)
    hits.sort(key=lambda h: (h["start"], -h["conf"]))
    kept: List[Dict] = []
    seen = set()
    by_field: Dict[str, List[Dict]] = {}
    for h in hits:
        # 同一区间只留置信最高的一条（避免两条规则框同一段文字）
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
        "ok": True, "engine": ENGINE, "uses_llm": False, "egress": "none",
        "chars": len(text), "fields": kept, "conflicts": conflicts,
        "stats": {"total": len(kept), "auto": auto,
                  "review": len(kept) - auto,
                  "rules_fired": sorted({h["rule_id"] for h in kept})},
    }


# ---------------- 英文单证术语候选（纯统计，不调模型） ----------------
_EN_TERMS = {
    "LETTER OF INDEMNITY": "赔付保证函",
    "BILL OF LADING": "海运提单",
    "COMMERCIAL INVOICE": "商业发票",
    "CARGO RELEASE NOTICE": "放货通知",
    "CERTIFICATE OF QUALITY": "质量证书",
    "CERTIFICATE OF QUANTITY": "数量证书",
    "CERTIFICATE OF ORIGIN": "原产地证",
    "INSURANCE POLICY": "保险单",
    "PACKING LIST": "装箱单",
    "ISSUING BANK": "开证行",
    "BENEFICIARY": "受益人",
    "APPLICANT": "开证申请人",
    "DOCUMENTARY CREDIT": "跟单信用证",
    "UCP 600": "跟单信用证统一惯例 UCP600",
    "FULL SET": "全套单据",
    "CLEAN ON BOARD": "清洁已装船",
    "PRICE TERMS": "价格条款",
    "UNIT PRICE": "单价",
    "TOTAL AMOUNT": "总金额",
    "DISCREPANCIES": "不符点",
    "COURIER SERVICE": "快递寄单",
    "PARTIAL SHIPMENTS": "分批装运",
    "TRANSSHIPMENT": "转运",
    "PORT OF LOADING": "装运港",
    "PORT OF DISCHARGE": "目的港",
    "LATEST DATE OF SHIPMENT": "最迟装运日",
}


def suggest_terms_en(text: str, limit: int = 12) -> List[Dict]:
    """从英文单证里认领「行业固定说法」（如 BILL OF LADING），返回出现次数与首现位置。"""
    text = text or ""
    found = []
    for term, zh in _EN_TERMS.items():
        n = text.count(term)
        if n <= 0:
            continue
        pos = text.find(term)
        found.append({"term": term, "zh": zh, "count": n, "why": zh,
                      "start": pos, "end": pos + len(term)})
    found.sort(key=lambda x: (-(x["count"] * len(x["term"])), -x["count"], x["term"]))
    return found[:limit]


# ---------------- 中文外贸种子词表（大湾区/外贸通用，可离线扩展） ----------------
_CN_TERMS = [
    "贸易术语", "离岸价", "到岸价", "信用证", "跟单信用证", "不可撤销",
    "最迟装运期", "装运港", "目的港", "分批装运", "转运", "溢短装",
    "商业发票", "形式发票", "装箱单", "海运提单", "提单", "原产地证", "保险单",
    "报关单", "检验证书", "装船通知", "电汇", "托收", "结汇", "清关", "报关",
    "关税", "汇率", "索赔", "仲裁", "不可抗力", "履约保证金", "预付款", "尾款",
    "质保金", "验收", "交付", "船东", "原油运输船", "超大型原油运输船",
    "日常经营性合同", "出口合同", "进口合同", "外贸合同", "加工贸易",
    "海关特殊监管区域", "保税", "一般贸易", "跨境贸易", "跨境电商",
    "进口产品", "招标文件", "投标文件", "最高限价", "预算金额", "采购单位",
    "代理机构", "合同履行期限", "开标时间", "截止时间", "项目编号", "政府采购",
    "招标公告", "中标公告", "光伏组件", "锂电池", "新能源汽车", "家用电器",
    "纺织服装", "建材", "消费电子", "预制菜", "水产品", "家具", "五金",
]


def suggest_terms_cn(text: str, limit: int = 10) -> List[Dict]:
    """中文外贸种子词表命中（带次数与首现位置），可直接扩展成企业自己的词库。"""
    text = text or ""
    found = []
    for term in _CN_TERMS:
        n = text.count(term)
        if n <= 0:
            continue
        pos = text.find(term)
        found.append({"term": term, "count": n, "why": "外贸种子词表",
                      "start": pos, "end": pos + len(term)})
    found.sort(key=lambda x: (-(x["count"] * len(x["term"])), -x["count"], x["term"]))
    picked: List[Dict] = []
    for f in found:
        if any(f["term"] in p["term"] or p["term"] in f["term"] for p in picked):
            continue
        picked.append(f)
        if len(picked) >= limit:
            break
    return picked
