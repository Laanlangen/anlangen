"""三期「有判断力」：文档类型分类器 + 关键句打分 + 逐字段阈值校准（纯标准库）。

不依赖大模型，但按可解释的强基线做满：
- 分类器：字符 2–4 gram TF-IDF 加权的多项式朴素贝叶斯 + 类质心余弦相似度融合；
  按企业独立训练/预测，保留判别力最强的 n-gram 作为解释；未训练时退回外贸单证先验
  规则并明确标 `source: "prior"`，不冒充已学习。
- 关键句打分：TextRank 句子图中心性 + 日期/金额/义务/期限/单证术语/违约/付款/数量等
  线索特征 → 逻辑回归；冷启动先验即可用，人工对句子点「重要 / 不重要」后按本企业
  样本做带 L2 约束的 SGD 微调；抽 top N 时做相邻冗余去重。
- 校准与准确率：只用该企业自己的复核记录统计各置信分档实际通过率，附 Wilson 95%
  区间与 Beta 平滑通过率，给出推荐自动通过阈值（保持保守：n>=2 且通过率>=98% 的
  最低分档才给阈值，样本不足返回 None，不凭一条记录放权）。
"""
from __future__ import annotations

import json
import math
import re
from typing import Dict, List, Optional, Tuple

from . import store

KV_CLASSIFIER = "classifier_nb"
KV_KS_WEIGHTS = "key_sentence_weights"
KV_KS_SAMPLES = "key_sentence_samples"

_MODEL_V = 2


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
# 1) 文档类型分类器（字符 2–4 gram TF-IDF 朴素贝叶斯 + 质心余弦）
# ============================================================
_PRIOR_TYPES = {
    "跟单信用证": ("DOCUMENTARY CREDIT", "LETTER OF CREDIT", "SWIFT", "BENEFICIARY",
                   "APPLICANT", "UCP", "L/C", "信用证", "MT700", "41D", "46A"),
    "出口/进口合同": ("出口合同", "进口合同", "支付货币", "FOB", "CIF", "EXW", "争议解决",
                      "交货期", "装运", "合同标的", "合同金额", "PURCHASE CONTRACT",
                      "SALES CONTRACT"),
    "招标/采购公告": ("招标公告", "公开招标", "投标文件", "采购单位", "预算金额", "最高限价",
                      "开标时间", "中标", "项目编号", "采购人"),
    "报关/单证": ("报关单", "HS编码", "商品编码", "申报要素", "原产地", "装箱单", "提单",
                  "COMMERCIAL INVOICE", "PACKING LIST", "BILL OF LADING"),
    "商业发票": ("COMMERCIAL INVOICE", "INVOICE NO", "TOTAL AMOUNT", "SAY TOTAL",
                 "DESCRIPTION OF GOODS", "UNIT PRICE"),
}

_LABEL_LIMIT = 700        # 每类保留的高频 gram 上限
_CENTROID_LIMIT = 280     # 每类质心保留的加权 gram 上限
_GRAM_MAX_CHARS = 20000   # 长文只取前 2 万字符建词表


def _grams(text: str, limit_chars: int = _GRAM_MAX_CHARS) -> List[str]:
    """字符 2–4 gram（中文无需分词，英文按字符切同样能抓词形）。保留重复用于 TF。"""
    t = re.sub(r"\s+", "", (text or "")[:limit_chars].lower())
    out: List[str] = []
    for n in (2, 3, 4):
        for i in range(0, max(0, len(t) - n + 1)):
            out.append(t[i:i + n])
    return out


def _query_counts(text: str) -> Dict[str, int]:
    counts: Dict[str, int] = {}
    for g in _grams(text):
        counts[g] = counts.get(g, 0) + 1
    return counts


def _sublinear(c: int) -> float:
    return 1.0 + math.log(max(1, int(c)))


def prior_predict(text: str) -> Dict:
    t = (text or "").upper()
    hits_by: Dict[str, List[str]] = {}
    scores: Dict[str, float] = {}
    for label, kws in _PRIOR_TYPES.items():
        hits = [k for k in kws if k.upper() in t]
        if hits:
            # 长词/专业词权重更高（UCP、46A 比「装运」更说明问题）
            w = sum(1.0 + 0.15 * len(k) for k in hits)
            hits_by[label] = hits
            scores[label] = round(w, 3)
    if not scores:
        return {"label": "其他", "confidence": 0.3, "scores": {}, "source": "prior"}
    label = max(scores, key=lambda k: scores[k])
    ranked = sorted(scores.values(), reverse=True)
    margin = ranked[0] - (ranked[1] if len(ranked) > 1 else 0.0)
    conf = min(0.86, 0.46 + 0.06 * len(hits_by[label]) + 0.04 * min(margin, 4.0))
    return {"label": label, "confidence": round(conf, 3),
            "scores": {k: round(v, 3) for k, v in sorted(scores.items(),
                                                         key=lambda x: -x[1])},
            "why": hits_by[label], "source": "prior"}


def _fresh_model() -> Dict:
    return {"v": _MODEL_V, "labels": {}, "docs": 0, "df": {}}


def _upgrade_model(m):
    """兼容旧结构（只有 labels/docs），补 df 与 v。"""
    if not isinstance(m, dict) or not m.get("labels"):
        return None
    if m.get("v") == _MODEL_V and isinstance(m.get("df"), dict):
        return m
    return _fresh_model()


def _rebuild_label_stats(m: Dict) -> None:
    """重算 idf 与每类质心（只针对仍保留的 gram，防止 kv 无限膨胀）。"""
    n_docs = max(1, int(m.get("docs") or 0))
    vocab = set()
    for lab in m["labels"].values():
        vocab.update(lab.get("counts", {}).keys())
    df = {g: int(m.get("df", {}).get(g, 1)) for g in vocab}
    m["df"] = df
    for lab in m["labels"].values():
        counts = lab.get("counts", {})
        vec: Dict[str, float] = {}
        for g, c in counts.items():
            idf = math.log((n_docs + 1.0) / (df.get(g, 1) + 1.0)) + 1.0
            vec[g] = _sublinear(int(c)) * idf
        norm = math.sqrt(sum(v * v for v in vec.values())) or 1.0
        vec = {g: v / norm for g, v in vec.items()}
        top = sorted(vec.items(), key=lambda x: -x[1])[:_CENTROID_LIMIT]
        lab["centroid"] = {g: round(v, 5) for g, v in top}
        lab["total"] = int(sum(counts.values()))


def train_classifier(org: str, text: str, label: str) -> Dict:
    """用本企业自己标注的一条 (正文, 类型) 增量训练分类器（TF-IDF + 质心）。"""
    label = (label or "").strip()
    text = (text or "").strip()
    if not label or not text:
        return {"ok": False, "error": "需要 text 与 label"}
    m = _upgrade_model(_get_json(org, KV_CLASSIFIER, None)) or _fresh_model()
    counts = _query_counts(text)
    if not counts:
        return {"ok": False, "error": "正文没有可用字符"}
    lab = m["labels"].setdefault(label, {"total": 0, "counts": {}, "docs": 0, "centroid": {}})
    for g, c in counts.items():
        lab["counts"][g] = int(lab["counts"].get(g, 0)) + int(c)
    lab["docs"] = int(lab.get("docs", 0)) + 1
    if len(lab["counts"]) > _LABEL_LIMIT:
        top = sorted(lab["counts"].items(), key=lambda x: -x[1])[:_LABEL_LIMIT]
        lab["counts"] = dict(top)
    # 文档频次：每个 gram 每篇只计一次；只保留仍在类词表里的 gram，防止无限膨胀
    df = m.setdefault("df", {})
    for g in counts:
        if g in lab["counts"]:
            df[g] = int(df.get(g, 0)) + 1
    m["docs"] = int(m.get("docs", 0)) + 1
    _rebuild_label_stats(m)
    _set_json(org, KV_CLASSIFIER, m)
    return {"ok": True, "label": label, "docs": m["docs"], "labels": sorted(m["labels"]),
            "vocab": len(m["df"]), "version": _MODEL_V}


def predict_classifier(org: str, text: str) -> Dict:
    m = _upgrade_model(_get_json(org, KV_CLASSIFIER, None))
    if not m or not m.get("labels"):
        out = prior_predict(text)
        out["ok"] = True
        out["note"] = "尚未用本企业标注训练，当前为先验规则；标注几次后切换为专属分类器"
        return out
    labels = m["labels"]
    vocab = set()
    for lab in labels.values():
        vocab.update(lab.get("counts", {}).keys())
    qc = {g: c for g, c in _query_counts(text).items() if g in vocab}
    if not qc:
        out = prior_predict(text)
        out.update({"ok": True, "note": "文本与已学类型无共同特征，退回先验规则"})
        return out
    n_docs = max(1, int(m.get("docs") or 0))
    V = max(1, len(vocab))
    df = m.get("df") or {}
    nb_scores: Dict[str, float] = {}
    cos_scores: Dict[str, float] = {}
    for label, lab in labels.items():
        counts = lab.get("counts", {})
        total = max(1, int(lab.get("total") or sum(counts.values())))
        s = math.log(max(1, int(lab.get("docs", 1))) / n_docs)
        for g, c in qc.items():
            cnt = int(counts.get(g, 0))
            s += _sublinear(c) * math.log((cnt + 0.5) / (total + 0.5 * V))
        nb_scores[label] = s
        cent = lab.get("centroid") or {}
        qvec: Dict[str, float] = {}
        qn = 0.0
        for g, c in qc.items():
            idf = math.log((n_docs + 1.0) / (int(df.get(g, 1)) + 1.0)) + 1.0
            qvec[g] = _sublinear(c) * idf
            qn += qvec[g] * qvec[g]
        qn = math.sqrt(qn) or 1.0
        dot = 0.0
        for g, v in qvec.items():
            cw = cent.get(g)
            if cw:
                dot += (v / qn) * float(cw)
        cos_scores[label] = dot

    def _softmax(d: Dict[str, float], temp: float = 1.0) -> Dict[str, float]:
        mx = max(d.values())
        ex = {k: math.exp((v - mx) / temp) for k, v in d.items()}
        z = sum(ex.values()) or 1.0
        return {k: v / z for k, v in ex.items()}

    p_nb = _softmax(nb_scores)
    p_cos = _softmax(cos_scores, temp=0.16)
    probs = {k: 0.58 * p_nb.get(k, 0.0) + 0.42 * p_cos.get(k, 0.0) for k in labels}
    z = sum(probs.values()) or 1.0
    probs = {k: v / z for k, v in probs.items()}
    ranked = sorted(probs.items(), key=lambda x: -x[1])
    label = ranked[0][0]
    cent = labels[label].get("centroid") or {}
    why_terms = [g for g, w in sorted(
        ((g, float(cent.get(g, 0.0))) for g in qc if g in cent),
        key=lambda x: -x[1])[:8] if w > 0]
    return {"ok": True, "label": label, "confidence": round(probs[label], 3),
            "scores": {k: round(v, 3) for k, v in ranked},
            "why_terms": why_terms, "source": "learned",
            "trained_docs": int(m.get("docs", 0)), "algorithm": "tfidf-nb+centroid"}


# ============================================================
# 2) 关键句打分（TextRank 中心性 + 领域线索特征 + 逻辑回归）
# ============================================================
_KS_FEATURE_ORDER = [
    "bias", "pos_first", "pos_last", "centrality",
    "has_digit", "has_date", "has_amount", "has_percent",
    "has_obligation", "has_deadline", "has_party", "has_payment",
    "has_lc_term", "has_penalty", "has_quantity", "has_entity",
    "length_ok", "long_penalty",
]
_KS_PRIOR = {
    "bias": -2.35, "pos_first": 0.55, "pos_last": 0.35, "centrality": 1.25,
    "has_digit": 0.25, "has_date": 1.35, "has_amount": 1.5, "has_percent": 0.35,
    "has_obligation": 1.05, "has_deadline": 1.25, "has_party": 0.45,
    "has_payment": 0.65, "has_lc_term": 0.85, "has_penalty": 0.75,
    "has_quantity": 0.4, "has_entity": 0.35,
    "length_ok": 0.35, "long_penalty": -0.8,
}
_KS_LABELS = {
    "pos_first": "段首", "pos_last": "段尾", "centrality": "全文核心论题",
    "has_digit": "含数字", "has_date": "含日期", "has_amount": "含金额/币种",
    "has_percent": "含百分比", "has_obligation": "义务/强制词",
    "has_deadline": "期限/截止", "has_party": "当事方", "has_payment": "付款/结算",
    "has_lc_term": "单证/贸易术语", "has_penalty": "违约责任", "has_quantity": "数量/计量",
    "has_entity": "机构/实体", "long_penalty": "超长句",
}
_SENT_RX = re.compile(r"[^。！？!?；;\n]+[。！？!?；;\n]?")

_RE_DATE = re.compile(r"\d{4}\s*年|\d{4}[-/.]\d{1,2}[-/.]\d{1,2}|\d{1,2}\s*月\s*\d{1,2}\s*日")
_RE_AMOUNT = re.compile(r"[¥￥$€£]|USD|EUR|CNY|RMB|HKD|元|万元|亿元|美元|欧元|日元")
_RE_OBLIG = re.compile(r"应[当该]?|须|不得|必须|需要|负责|承担|保证|承诺|"
                       r"\bshall\b|\bmust\b|\brequired?\b|\bobligat", re.I)
_RE_DEADLINE = re.compile(r"截止|限期|期限|最迟|最晚|到期|有效期|交单期|装运期|交货期|"
                          r"之前|以前|前完成|within\s+\d+|not\s+later\s+than|"
                          r"no\s+later\s+than|\bdeadline\b|\bexpir|\bvalid\s+until\b|"
                          r"\blatest\b", re.I)
_RE_PARTY = re.compile(r"甲方|乙方|买方|卖方|申请人|受益人|开证行|采购人|招标人|中标人|"
                       r"供应商|applicant|beneficiary|issuing\s+bank|"
                       r"negotiating\s+bank|buyer|seller|supplier", re.I)
_RE_PAYMENT = re.compile(r"付款|支付|结算|预付|定金|尾款|汇款|议付|承兑|"
                         r"\bpayment\b|\bpay\b|\bT/T\b|\bL/C\b|\bnegotiat", re.I)
_RE_LCTERM = re.compile(r"信用证|提单|装箱单|发票|保险单|报关|清关|原产地|检验证书|"
                        r"单证|单据|装运|分批|转运|最迟装运|UCP600|"
                        r"bill\s+of\s+lading|packing\s+list|commercial\s+invoice|"
                        r"certificate\s+of\s+origin|insurance\s+policy|"
                        r"\bshipment\b|\bpartial\s+shipment\b|\btranshipment\b", re.I)
_RE_PENALTY = re.compile(r"违约|罚金|罚款|索赔|赔偿|滞期|滞纳|"
                         r"\bpenalt|\bliabilit|\bindemnif|\bdefault\b|\bdamages?\b", re.I)
_RE_QUANTITY = re.compile(r"\d+(?:,\d+)*(?:\.\d+)?\s*(?:吨|公吨|箱|件|套|台|辆|艘|个|"
                          r"pcs|units?|tons?|mt|barrels?|containers?)\b", re.I)
_RE_ENTITY = re.compile(r"公司|集团|银行|大学|学院|研究院|委员会|中心|"
                        r"CO\.,?\s*LTD|LIMITED|INC\.?|CORP\.?|BANK|UNIVERSITY|"
                        r"INSTITUTE|COLLEGE", re.I)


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


def _sim_tokens(sent: str) -> set:
    s = sent.lower()
    toks = set(re.findall(r"[a-z0-9]+", s))
    for seg in re.findall(r"[\u4e00-\u9fa5]+", s):
        if len(seg) == 1:
            toks.add(seg)
        for i in range(len(seg) - 1):
            toks.add(seg[i:i + 2])
    return toks


def _textrank_centrality(sents: List[str], iters: int = 12, damp: float = 0.85) -> List[float]:
    """句子图 PageRank：和全文其他句子共享词越多，越可能是核心句。返回 0..1。"""
    n = len(sents)
    if n <= 1:
        return [1.0] * n
    toks = [_sim_tokens(s) for s in sents[:400]]
    if n > 400:
        toks += [set() for _ in range(n - 400)]
    sim = [[0.0] * n for _ in range(n)]
    for i in range(n):
        a = toks[i]
        if not a:
            continue
        for j in range(i + 1, n):
            b = toks[j]
            if not b:
                continue
            inter = len(a & b)
            if not inter:
                continue
            v = inter / math.sqrt(len(a) * len(b))
            sim[i][j] = sim[j][i] = v
    out_sum = [sum(row) or 1.0 for row in sim]
    pr = [1.0 / n] * n
    for _ in range(iters):
        nxt = [0.0] * n
        for i in range(n):
            acc = 0.0
            row = sim[i]
            for j in range(n):
                if row[j]:
                    acc += pr[j] * row[j] / out_sum[j]
            nxt[i] = (1.0 - damp) / n + damp * acc
        pr = nxt
    mx = max(pr) or 1.0
    return [v / mx for v in pr]


def _sent_features(sent: str, idx: int, total: int, centrality: float = 0.0) -> Dict[str, float]:
    t = sent or ""
    ratio = idx / max(1, total - 1) if total > 1 else 0.0
    has = lambda rx: 1.0 if rx.search(t) else 0.0
    return {
        "bias": 1.0,
        "pos_first": 1.0 if ratio <= 0.2 else 0.0,
        "pos_last": 1.0 if ratio >= 0.8 else 0.0,
        "centrality": round(max(0.0, min(1.0, float(centrality))), 4),
        "has_digit": 1.0 if re.search(r"\d", t) else 0.0,
        "has_date": has(_RE_DATE),
        "has_amount": has(_RE_AMOUNT),
        "has_percent": 1.0 if re.search(r"\d+(?:\.\d+)?\s*%", t) else 0.0,
        "has_obligation": has(_RE_OBLIG),
        "has_deadline": has(_RE_DEADLINE),
        "has_party": has(_RE_PARTY),
        "has_payment": has(_RE_PAYMENT),
        "has_lc_term": has(_RE_LCTERM),
        "has_penalty": has(_RE_PENALTY),
        "has_quantity": has(_RE_QUANTITY),
        "has_entity": has(_RE_ENTITY),
        "length_ok": 1.0 if 10 <= len(t) <= 220 else 0.0,
        "long_penalty": 1.0 if len(t) > 300 else 0.0,
    }


def _sigmoid(x: float) -> float:
    if x >= 0:
        z = math.exp(-x)
        return 1.0 / (1.0 + z)
    z = math.exp(x)
    return z / (1.0 + z)


def _ks_weights(org: str) -> Tuple[Dict[str, float], bool]:
    w = _get_json(org, KV_KS_WEIGHTS, None)
    if not isinstance(w, dict):
        return dict(_KS_PRIOR), False
    out = dict(_KS_PRIOR)
    out.update({k: float(v) for k, v in w.items()
                if k in _KS_PRIOR and isinstance(v, (int, float))})
    return out, True


def _sentence_score(sent: str, idx: int, total: int, centrality: float,
                    w: Dict[str, float]) -> Tuple[float, Dict[str, float], List[str]]:
    f = _sent_features(sent, idx, total, centrality)
    logit = sum(w.get(k, 0.0) * v for k, v in f.items())
    why = [k for k in _KS_FEATURE_ORDER if k not in ("bias", "length_ok") and f.get(k)]
    return _sigmoid(logit), f, why


def _mmr_select(cands: List[Dict], top: int) -> List[Dict]:
    """最大边际相关：优先与已选句子不重复的，避免连选三句都是同一条款复述。"""
    pool = list(cands)
    picked: List[Dict] = []
    toks = {id(c): _sim_tokens(c["text"]) for c in pool}
    while pool and len(picked) < top:
        best_i, best_val = 0, -1.0
        for i, c in enumerate(pool):
            a = toks[id(c)]
            red = 0.0
            for p in picked:
                b = toks[id(p)]
                if a and b:
                    red = max(red, len(a & b) / math.sqrt(len(a) * len(b)))
            val = c["score"] - 0.18 * red
            if val > best_val:
                best_i, best_val = i, val
        picked.append(pool.pop(best_i))
    return picked


def key_sentences(org: str, text: str, top: int = 5) -> Dict:
    """给正文句子打分，返回最值得看的 top N（带原文偏移，可点回）。"""
    text = text or ""
    sents = split_sentences(text)
    if not sents:
        return {"ok": True, "source": "empty", "sentences": []}
    w, learned = _ks_weights(org)
    cent = _textrank_centrality([s["text"] for s in sents])
    scored = []
    total = len(sents)
    for i, s in enumerate(sents):
        score, _f, why_keys = _sentence_score(s["text"], i, total, cent[i], w)
        scored.append({**s, "idx": i, "score": round(score, 3),
                       "centrality": round(cent[i], 3),
                       "why_keys": why_keys,
                       "why": [_KS_LABELS.get(k, k) for k in why_keys]})
    top_n = max(1, int(top or 5))
    picked = _mmr_select(scored, top_n)
    picked.sort(key=lambda x: x["start"])
    return {"ok": True, "source": "learned" if learned else "prior",
            "algorithm": "textrank+lr", "weights": {k: round(v, 3) for k, v in w.items()},
            "total_sentences": total, "sentences": picked}


def feedback_sentence(org: str, doc_id: int, idx: int, label: int,
                      by_tid: str = "", by_label: str = "") -> Dict:
    """人工标记某句重要(1)/不重要(0)，入本企业样本池，满 5 条自动微调权重。"""
    with store._conn(org) as c:
        d = c.execute("SELECT text FROM docs WHERE id=?", (int(doc_id),)).fetchone()
    if not d:
        return {"ok": False, "error": "没有这份文档（或不属于本企业）"}
    text = d["text"] or ""
    sents = split_sentences(text)
    if idx < 0 or idx >= len(sents):
        return {"ok": False, "error": "句子序号越界（共 %d 句）" % len(sents)}
    cent = _textrank_centrality([s["text"] for s in sents])
    f = _sent_features(sents[idx]["text"], idx, len(sents), cent[idx])
    samples = _get_json(org, KV_KS_SAMPLES, [])
    if not isinstance(samples, list):
        samples = []
    samples.append({"doc_id": int(doc_id), "idx": int(idx), "y": 1 if int(label) else 0,
                    "f": f, "v": _MODEL_V,
                    "by": by_tid or by_label or "", "text": sents[idx]["text"][:120]})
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
    if not isinstance(samples, list) or len(samples) < 2:
        return {"ok": False, "error": "标注句子不足 2 条"}
    w = dict(_KS_PRIOR)
    lr = 0.22
    for _ in range(45):
        for s in samples:
            x = s.get("f") or {}
            y = float(s.get("y", 0))
            p = _sigmoid(sum(w.get(k, 0.0) * float(v) for k, v in x.items() if k in w))
            g = y - p
            for k in _KS_FEATURE_ORDER:
                xv = float(x.get(k, 0.0) or 0.0)
                w[k] += lr * g * xv - 0.018 * (w[k] - _KS_PRIOR[k])
    _set_json(org, KV_KS_WEIGHTS, {k: round(v, 4) for k, v in w.items()})
    correct, loss = 0, 0.0
    for s in samples:
        f = s.get("f") or {}
        p = _sigmoid(sum(w.get(k, 0.0) * float(v) for k, v in f.items() if k in w))
        y = 1 if s.get("y") else 0
        if (p >= 0.5) == (y == 1):
            correct += 1
        p = min(1 - 1e-6, max(1e-6, p))
        loss += -(y * math.log(p) + (1 - y) * math.log(1 - p))
    return {"ok": True, "samples": len(samples),
            "train_accuracy": round(correct / len(samples), 3),
            "log_loss": round(loss / len(samples), 3),
            "weights": {k: round(v, 3) for k, v in w.items()}}


# ============================================================
# 3) 逐字段置信校准 + 准确率报告（只用本企业复核记录）
# ============================================================
def _wilson(k: int, n: int, z: float = 1.96) -> Tuple[float, float]:
    """二项比例 Wilson 95% 区间；小样本不虚高（n=2 全过也不会说 100% 稳）。"""
    if n <= 0:
        return 0.0, 0.0
    p = k / n
    den = 1.0 + z * z / n
    center = (p + z * z / (2 * n)) / den
    half = z * math.sqrt((p * (1 - p) + z * z / (4 * n)) / n) / den
    return max(0.0, center - half), min(1.0, center + half)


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
    ece_num, ece_den = 0.0, 0
    for f, d in sorted(fields.items(), key=lambda x: x[0]):
        reviewed = d["confirmed"] + d["corrected"] + d["rejected"]
        d["reviewed"] = reviewed
        d["precision"] = round(d["confirmed"] / reviewed, 3) if reviewed else None
        curve = []
        best_thr = None
        for b in sorted(buckets.get(f, {})):
            n, ok = buckets[f][b]
            rate = round(ok / n, 3) if n else 0.0
            lo, hi = _wilson(ok, n)
            adj = round((ok + 1.0) / (n + 2.0), 3)   # Beta(1,1) 平滑
            curve.append({"bucket": round(b, 2), "n": n, "pass": ok, "pass_rate": rate,
                          "wilson_low": round(lo, 3), "wilson_high": round(hi, 3),
                          "adjusted_rate": adj, "recommended": False})
            if n:
                ece_num += n * abs(rate - min(1.0, max(0.0, b + 0.025)))
                ece_den += n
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
            "ece": round(ece_num / ece_den, 3) if ece_den else None,
            "fields": report_fields, "thresholds": thresholds,
            "note": "阈值只由本企业自己的复核记录计算；样本不足的字段保持 None（暂不放权）；"
                    "wilson_low 是小样本保守下界"}


def calibration_report(org: str, field: str) -> Dict:
    rep = accuracy_report(org)
    f = rep["fields"].get(field)
    if not f:
        return {"ok": False, "error": "本企业暂无该字段的复核记录"}
    return {"ok": True, "field": field, "threshold": rep["thresholds"].get(field),
            **f}
