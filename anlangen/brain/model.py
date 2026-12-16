"""三期「有判断力」：文档类型分类器 + 关键句打分 + 逐字段阈值校准（纯标准库）。

- 分类器：字符 2–3 gram 多项式朴素贝叶斯，按企业独立训练/预测；未训练时退回
  外贸单证先验规则（并明确标 `source: "prior"`，不冒充已学习）。
- 关键句打分：位置/数字/日期/金额/义务词等特征的逻辑回归；先验权重在冷启动
  就能工作，人工对句子点「重要 / 不重要」后按本企业样本做 SGD 微调并保留可解释权重。
- 校准与准确率：只用该企业自己的复核记录统计「各置信分档实际通过率」，给出
  推荐自动通过阈值（n>=2 且通过率>=98% 的最低分档）——查表计数，不是黑箱训练。
"""
from __future__ import annotations

import json
import math
import re
from typing import Dict, List, Optional

from . import store

KV_CLASSIFIER = "classifier_nb"
KV_KS_WEIGHTS = "key_sentence_weights"
KV_KS_SAMPLES = "key_sentence_samples"


# ---------------- kv 小工具 ----------------
def _get_json(org: str, key: str, default):
    with store._conn(org) as c:
        r = c.execute("SELECT v FROM kv WHERE k=?", (key,)).fetchone()
    if not r:
        return default
    try:
        return json.loads(r["v"])
    except Exception:
        return default


def _set_json(org: str, key: str, val) -> None:
    with store._conn(org) as c:
        c.execute("INSERT INTO kv(k,v) VALUES(?,?) ON CONFLICT(k) DO UPDATE SET v=excluded.v",
                  (key, json.dumps(val, ensure_ascii=False)))
        c.commit()


# ============================================================
# 1) 文档类型分类器（字符 2–3 gram 朴素贝叶斯）
# ============================================================
_PRIOR_TYPES = {
    "跟单信用证": ("DOCUMENTARY CREDIT", "LETTER OF CREDIT", "SWIFT", "BENEFICIARY",
                   "APPLICANT", "UCP", "L/C", "信用证"),
    "出口/进口合同": ("出口合同", "进口合同", "支付货币", "FOB", "CIF", "EXW", "争议解决",
                      "交货期", "装运", "合同标的", "合同金额"),
    "招标/采购公告": ("招标公告", "公开招标", "投标文件", "采购单位", "预算金额", "最高限价",
                      "开标时间", "中标"),
    "报关/单证": ("报关单", "HS编码", "商品编码", "申报要素", "原产地", "装箱单", "提单"),
    "商业发票": ("COMMERCIAL INVOICE", "INVOICE NO", "PACKING LIST", "TOTAL AMOUNT"),
}


def _grams(text: str, limit_chars: int = 12000) -> List[str]:
    t = re.sub(r"\s+", "", (text or "")[:limit_chars].lower())
    out: List[str] = []
    for n in (2, 3):
        for i in range(0, max(0, len(t) - n + 1)):
            out.append(t[i:i + n])
    return out


def prior_predict(text: str) -> Dict:
    t = (text or "").upper()
    scores = {}
    for label, kws in _PRIOR_TYPES.items():
        hits = [k for k in kws if k.upper() in t]
        if hits:
            scores[label] = {"hits": hits, "score": len(hits)}
    if not scores:
        return {"label": "其他", "confidence": 0.3, "scores": {}, "source": "prior"}
    label = max(scores, key=lambda k: scores[k]["score"])
    conf = min(0.8, 0.45 + 0.08 * scores[label]["score"])
    return {"label": label, "confidence": round(conf, 3),
            "scores": {k: round(v["score"], 3) for k, v in scores.items()},
            "why": scores[label]["hits"], "source": "prior"}


def train_classifier(org: str, text: str, label: str) -> Dict:
    """用本企业自己标注的一条 (正文, 类型) 增量训练字符 n-gram 分类器。"""
    label = (label or "").strip()
    text = (text or "").strip()
    if not label or not text:
        return {"ok": False, "error": "需要 text 与 label"}
    m = _get_json(org, KV_CLASSIFIER, {"labels": {}, "docs": 0})
    grams = _grams(text)
    lab = m["labels"].setdefault(label, {"total": 0, "counts": {}})
    for g in grams:
        lab["counts"][g] = lab["counts"].get(g, 0) + 1
    # 每类只留频次最高的 400 个 gram，防止库无限膨胀；total 按保留后计数重算
    if len(lab["counts"]) > 400:
        top = sorted(lab["counts"].items(), key=lambda x: -x[1])[:400]
        lab["counts"] = dict(top)
    lab["total"] = sum(int(v) for v in lab["counts"].values())
    m["docs"] = int(m.get("docs", 0)) + 1
    _set_json(org, KV_CLASSIFIER, m)
    return {"ok": True, "label": label, "docs": m["docs"], "labels": sorted(m["labels"])}


def predict_classifier(org: str, text: str) -> Dict:
    m = _get_json(org, KV_CLASSIFIER, None)
    if not m or not m.get("labels"):
        out = prior_predict(text)
        out["ok"] = True
        out["note"] = "尚未用本企业标注训练，当前为先验规则；标注几次后切换为专属分类器"
        return out
    labels = m["labels"]
    vocab = set()
    for lab in labels.values():
        vocab.update(lab["counts"].keys())
    V = max(1, len(vocab))
    # 只拿「模型认识的」gram 参与打分：未登录词对所有类都一样，不该按长短偏袒
    grams = [g for g in set(_grams(text)) if g in vocab]
    if not grams:
        out = prior_predict(text)
        out.update({"ok": True, "note": "文本与已学类型无共同特征，退回先验规则"})
        return out
    scores: Dict[str, float] = {}
    for label, lab in labels.items():
        total = max(1, int(lab["total"]))
        s = math.log(1.0 / len(labels))
        for g in grams:
            c = int(lab["counts"].get(g, 0))
            s += math.log((c + 1.0) / (total + V))
        scores[label] = s
    mx = max(scores.values())
    exps = {k: math.exp(v - mx) for k, v in scores.items()}
    z = sum(exps.values()) or 1.0
    probs = {k: v / z for k, v in exps.items()}
    label = max(probs, key=lambda k: probs[k])
    return {"ok": True, "label": label, "confidence": round(probs[label], 3),
            "scores": {k: round(v, 3) for k, v in sorted(probs.items(), key=lambda x: -x[1])},
            "source": "learned", "trained_docs": int(m.get("docs", 0))}


# ============================================================
# 2) 关键句打分（逻辑回归；先验可解释，样本微调）
# ============================================================
_KS_FEATURES = ["bias", "pos_first", "pos_last", "has_digit", "has_date", "has_amount",
                "has_percent", "has_obligation", "has_party", "length_ok", "long_penalty"]
_KS_PRIOR = {
    "bias": -1.9, "pos_first": 0.7, "pos_last": 0.45, "has_digit": 0.35,
    "has_date": 1.5, "has_amount": 1.6, "has_percent": 0.4, "has_obligation": 1.2,
    "has_party": 0.5, "length_ok": 0.4, "long_penalty": -0.9,
}
_SENT_RX = re.compile(r"[^。！？!?；;\n]+[。！？!?；;\n]?")


def split_sentences(text: str, min_len: int = 6) -> List[Dict]:
    out: List[Dict] = []
    for m in _SENT_RX.finditer(text or ""):
        raw = m.group(0)
        if len(raw.strip()) < min_len:
            continue
        s = m.start() + (len(raw) - len(raw.lstrip()))
        e = m.end() - (len(raw) - len(raw.rstrip()))
        if e > s:
            out.append({"text": text[s:e], "start": s, "end": e})
    return out


def _sent_features(sent: str, idx: int, total: int) -> Dict[str, float]:
    t = sent or ""
    ratio = idx / max(1, total - 1) if total > 1 else 0.0
    has = lambda p: 1.0 if re.search(p, t) else 0.0
    return {
        "bias": 1.0,
        "pos_first": 1.0 if ratio <= 0.2 else 0.0,
        "pos_last": 1.0 if ratio >= 0.8 else 0.0,
        "has_digit": 1.0 if re.search(r"\d", t) else 0.0,
        "has_date": has(r"\d{4}\s*年|\d{4}[-/.]\d{1,2}[-/.]\d{1,2}|\d{6}[\u4e00-\u9fa5]|20\d{2}-\d{2}-\d{2}"),
        "has_amount": has(r"[¥￥$]|USD|EUR|CNY|元|万元|亿元|美元"),
        "has_percent": has(r"\d+(?:\.\d+)?\s*%"),
        "has_obligation": has(r"应[当该]?|须|不得|必须|需要|截止|限期|前完成|不得超过|"
                              r"within|shall|must|not later than|no later than"),
        "has_party": has(r"甲方|乙方|买方|卖方|申请人|受益人|开证行|采购人|applicant|"
                         r"beneficiary|issuing bank|negotiating bank"),
        "length_ok": 1.0 if 10 <= len(t) <= 220 else 0.0,
        "long_penalty": 1.0 if len(t) > 300 else 0.0,
    }


def _sigmoid(x: float) -> float:
    if x >= 0:
        z = math.exp(-x)
        return 1.0 / (1.0 + z)
    z = math.exp(x)
    return z / (1.0 + z)


def _ks_weights(org: str) -> Dict[str, float]:
    w = _get_json(org, KV_KS_WEIGHTS, None)
    if not w:
        return dict(_KS_PRIOR)
    out = dict(_KS_PRIOR)
    out.update({k: float(v) for k, v in w.items() if k in _KS_PRIOR})
    return out


def key_sentences(org: str, text: str, top: int = 5) -> Dict:
    """给正文句子打分，返回最值得看的 top N（带原文偏移，可点回）。"""
    text = text or ""
    sents = split_sentences(text)
    if not sents:
        return {"ok": True, "source": "empty", "sentences": []}
    w = _ks_weights(org)
    learned = _get_json(org, KV_KS_WEIGHTS, None) is not None
    scored = []
    total = len(sents)
    for i, s in enumerate(sents):
        f = _sent_features(s["text"], i, total)
        logit = sum(w.get(k, 0.0) * v for k, v in f.items())
        why = [k for k, v in f.items() if v and k not in ("bias", "length_ok")]
        scored.append({**s, "idx": i, "score": round(_sigmoid(logit), 3), "why": why})
    scored.sort(key=lambda x: (-x["score"], x["start"]))
    picked = scored[:max(1, int(top or 5))]
    picked.sort(key=lambda x: x["start"])
    return {"ok": True, "source": "learned" if learned else "prior",
            "weights": {k: round(v, 3) for k, v in w.items()},
            "total_sentences": total, "sentences": picked}


def feedback_sentence(org: str, doc_id: int, idx: int, label: int,
                      by_tid: str = "", by_label: str = "") -> Dict:
    """人工标记某句重要(1)/不重要(0)，入本企业样本池，满 5 条自动微调权重。"""
    with store._conn(org) as c:
        d = c.execute("SELECT text FROM docs WHERE id=?", (int(doc_id),)).fetchone()
    if not d:
        return {"ok": False, "error": "没有这份文档（或不属于本企业）"}
    sents = split_sentences(d["text"])
    if idx < 0 or idx >= len(sents):
        return {"ok": False, "error": "句子序号越界（共 %d 句）" % len(sents)}
    f = _sent_features(sents[idx]["text"], idx, len(sents))
    samples = _get_json(org, KV_KS_SAMPLES, [])
    samples.append({"doc_id": int(doc_id), "idx": int(idx), "y": 1 if int(label) else 0,
                    "f": f, "by": by_tid or by_label or "", "text": sents[idx]["text"][:120]})
    samples = samples[-500:]
    _set_json(org, KV_KS_SAMPLES, samples)
    out = {"ok": True, "samples": len(samples), "trained": False}
    if len(samples) >= 5:
        tr = train_key_sentences(org)
        out.update({"trained": bool(tr.get("ok")), "weights": tr.get("weights")})
    return out


def train_key_sentences(org: str) -> Dict:
    """在本企业句子样本上做逻辑回归 SGD（带向先验的 L2 约束，避免小样本跑飞）。"""
    samples = _get_json(org, KV_KS_SAMPLES, [])
    if len(samples) < 2:
        return {"ok": False, "error": "标注句子不足 2 条"}
    w = dict(_KS_PRIOR)
    lr = 0.25
    for _ in range(40):
        for s in samples:
            x = s.get("f") or {}
            y = float(s.get("y", 0))
            p = _sigmoid(sum(w.get(k, 0.0) * float(v) for k, v in x.items()))
            g = y - p
            for k in _KS_FEATURES:
                xv = float(x.get(k, 0.0))
                if xv:
                    w[k] += lr * g * xv - 0.015 * (w[k] - _KS_PRIOR[k])
    _set_json(org, KV_KS_WEIGHTS, {k: round(v, 4) for k, v in w.items()})
    return {"ok": True, "samples": len(samples),
            "weights": {k: round(v, 3) for k, v in w.items()}}


# ============================================================
# 3) 逐字段置信校准 + 准确率报告（只用本企业复核记录）
# ============================================================
def accuracy_report(org: str) -> Dict:
    """查表统计：每个字段在各置信分档上的实际通过率与建议自动阈值。"""
    with store._conn(org) as c:
        rows = c.execute(
            "SELECT field, label, conf, status, review_action FROM extractions").fetchall()
    fields: Dict[str, Dict] = {}
    buckets: Dict[str, Dict[float, List[int]]] = {}  # field -> {bucket_start: [n, pass]}
    for r in rows:
        f = r["field"]
        d = fields.setdefault(f, {"label": r["label"] or f, "total": 0, "auto": 0,
                                  "review": 0, "confirmed": 0, "corrected": 0,
                                  "rejected": 0, "pending": 0, "unreviewed_auto": 0})
        d["total"] += 1
        act = (r["review_action"] or "").strip()
        if act == "confirm":
            d["confirmed"] += 1
        elif act == "correct":
            d["corrected"] += 1
        elif act == "reject":
            d["rejected"] += 1
        elif r["status"] == "auto":
            d["unreviewed_auto"] += 1
        else:
            d["pending"] += 1
        if act in ("confirm", "correct", "reject"):
            conf = float(r["conf"] or 0.0)
            b = math.floor(conf * 20 + 1e-9) / 20.0
            cell = buckets.setdefault(f, {}).setdefault(b, [0, 0])
            cell[0] += 1
            if act == "confirm":
                cell[1] += 1
    report_fields: Dict[str, Dict] = {}
    thresholds: Dict[str, Optional[float]] = {}
    for f, d in sorted(fields.items(), key=lambda x: x[0]):
        reviewed = d["confirmed"] + d["corrected"] + d["rejected"]
        d["reviewed"] = reviewed
        d["precision"] = round(d["confirmed"] / reviewed, 3) if reviewed else None
        curve = []
        best_thr = None
        for b in sorted(buckets.get(f, {})):
            n, ok = buckets[f][b]
            rate = round(ok / n, 3) if n else 0.0
            curve.append({"bucket": round(b, 2), "n": n, "pass": ok, "pass_rate": rate,
                          "recommended": False})
            if best_thr is None and n >= 2 and ok / n >= 0.98:
                best_thr = round(b, 2)
        if best_thr is not None:
            for item in curve:
                if item["bucket"] >= best_thr and item["n"] >= 2 and item["pass_rate"] >= 0.98:
                    item["recommended"] = True
        thresholds[f] = best_thr
        report_fields[f] = {**d, "curve": curve}
    total_reviewed = sum(d["reviewed"] for d in report_fields.values())
    total_confirmed = sum(d["confirmed"] for d in report_fields.values())
    return {"ok": True, "org_fields": len(report_fields),
            "reviewed": total_reviewed,
            "precision": round(total_confirmed / total_reviewed, 3) if total_reviewed else None,
            "fields": report_fields, "thresholds": thresholds,
            "note": "阈值只由本企业自己的复核记录计算；样本不足的字段保持 None（暂不放权）"}


def calibration_report(org: str, field: str) -> Dict:
    rep = accuracy_report(org)
    f = rep["fields"].get(field)
    if not f:
        return {"ok": False, "error": "本企业暂无该字段的复核记录"}
    return {"ok": True, "field": field, "threshold": rep["thresholds"].get(field),
            **f}
