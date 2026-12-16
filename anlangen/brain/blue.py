"""四期「红蓝双通道」：本地脱敏 → 蓝区外发预览 → 逐次授权 → 回填 → 出站哈希链台账。

硬规矩（不是标语，是代码里的闸）：
- 红区：解析、抽取、学习全在本地，`uses_llm=False`，`egress=0`。
- 蓝区：只有用户看过「脱敏后的预览」并**逐次明确授权**才允许调用大模型；
  发出去的只能是占位符文本（<ORG_1>、<AMOUNT_1>…），原件与映射表只留本地。
- `ANLANGEN_AIRGAP=1`（或 true/yes/on）时蓝区硬禁用：任何外发直接拒绝；
  台账记录为 0，可导出「零外发证明」。
- 每次外发（含失败尝试）都写 `egress` 表，`prev_hash → hash` 哈希链可离线重算校验。
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import secrets
from typing import Callable, Dict, List, Optional

from . import store

# ---------------- 脱敏规则（先本地识别，再统一替换成一致占位符） ----------------
_AMOUNT = (r"\d+(?:\.\d+)?\s*[-—~]\s*\d+(?:\.\d+)?\s*(?:亿元|万元|亿美元|万美元|美元)|"
           r"(?:USD|EUR|CNY|HKD|RMB|US\$|HK\$|[$¥￥])\s?\d[\d,]*(?:\.\d+)?"
           r"(?:\s*(?:亿元|万元|元|亿美元|万美元|美元))?|"
           r"\d[\d,，]*(?:\.\d+)?\s*(?:亿元|万元|亿美元|万美元)")

_RULES = [
    ("EMAIL", re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}"), 0),
    ("URL", re.compile(r"https?://[^\s，。；；)）]+"), 0),
    ("PERSON", re.compile(r"(?:(?<=联系人：)|(?<=联系人:)|(?<=法定代表人：)|(?<=法定代表人:)|"
                          r"(?<=姓名：)|(?<=姓名:)|(?<=签字：)|(?<=签字:)|(?<=联系人：\s))"
                          r"\s*([\u4e00-\u9fa5]{2,4})"), 1),
    ("ID", re.compile(r"(?<![A-Za-z0-9])[A-Z0-9]{18}(?![A-Za-z0-9])"), 0),
    ("PHONE", re.compile(r"(?<!\d)1[3-9]\d{9}(?!\d)"), 0),
    ("ACCT", re.compile(r"(?<!\d)\d{12,30}(?!\d)"), 0),
    ("AMOUNT", re.compile(_AMOUNT), 0),
    ("ORG", re.compile(r"[\u4e00-\u9fa5A-Za-z0-9（）()]{2,24}"
                       r"(?:股份有限公司|有限责任公司|有限公司|集团|银行|分行|支行)"), 0),
    ("ORG", re.compile(r"[A-Z][A-Z0-9&.,'\- ]{2,44}?"
                       r"(?:CO\.,?\s?LTD\.?|PTE\.?\s?LTD\.?|LIMITED|LTD\.?|INC\.?|LLC|"
                       r"CORPORATION|BANK)"), 0),
]


def mask_text(text: str):
    """把敏感项替换为一致占位符。返回 (masked, map, counts)。"""
    text = text or ""
    hits = []
    for cat, rx, grp in _RULES:
        for m in rx.finditer(text):
            s, e = m.span(grp)
            if e <= s:
                continue
            hits.append((s, e, cat, m.group(grp)))
    hits.sort(key=lambda x: (x[0], -(x[1] - x[0])))
    selected, last_end = [], -1
    for h in hits:
        if h[0] < last_end:
            continue
        selected.append(h)
        last_end = h[1]

    out: List[str] = []
    cur = 0
    mapping: Dict[str, str] = {}
    by_orig: Dict[tuple, str] = {}
    counts: Dict[str, int] = {}
    for s, e, cat, orig in selected:
        key = (cat, orig)
        if key in by_orig:
            ph = by_orig[key]
        else:
            counts[cat] = counts.get(cat, 0) + 1
            ph = "<%s_%d>" % (cat, counts[cat])
            by_orig[key] = ph
            mapping[ph] = orig
        out.append(text[cur:s])
        out.append(ph)
        cur = e
    out.append(text[cur:])
    return "".join(out), mapping, counts


def unmask(masked: str, mapping: Dict[str, str]) -> str:
    out = masked or ""
    for ph in sorted(mapping, key=len, reverse=True):
        out = out.replace(ph, mapping[ph])
    return out


# ---------------- 开关与状态 ----------------
def is_airgap() -> bool:
    return (os.environ.get("ANLANGEN_AIRGAP") or "").strip().lower() in ("1", "true", "yes", "on")


def status() -> Dict:
    from anlangen import llm
    airgap = is_airgap()
    if airgap:
        blue_state = "disabled(airgap)"
    elif llm.available():
        blue_state = "ready(needs_explicit_consent)"
    else:
        blue_state = "needs_key_or_caller(needs_explicit_consent)"
    return {"ok": True, "airgap": airgap, "blue": blue_state,
            "red": "local_only(uses_llm=false,egress=0)",
            "note": "红区默认本地；蓝区必须逐次授权且只发脱敏占位符文本" if not airgap
                    else "airgap 已开启：蓝区硬禁用，任何外发都会被拒绝并记 0 条台账"}


# ---------------- 外发会话：预览 → 授权 → 调用 → 回填 ----------------
def preview(org: str, text: str, purpose: str = "") -> Dict:
    masked, mapping, counts = mask_text(text)
    sid = secrets.token_hex(6)
    with store._conn(org) as c:
        c.execute("INSERT INTO blue_sessions(id,masked,map_json,purpose,status,created_at) "
                  "VALUES(?,?,?,?,?,?)",
                  (sid, masked, json.dumps(mapping, ensure_ascii=False), purpose or "",
                   "preview", store._now()))
        c.commit()
    kinds = {k: v for k, v in counts.items()}
    return {"ok": True, "session_id": sid, "masked": masked, "counts": kinds,
            "placeholders": sorted(mapping.keys(),
                                   key=lambda x: (x.split("_")[0], len(x), x)),
            "chars": len(masked), "airgap": is_airgap(),
            "note": "这是将要发出去的全部内容（已脱敏）；确认无误后带 consent=true 显式授权才会外发"}


def _echo(org: str) -> Dict:
    with store._conn(org) as c:
        r = c.execute("SELECT COUNT(*) AS n FROM egress").fetchone()
    return {"egress_records": int(r["n"]), "airgap": is_airgap()}


def _append_egress(org: str, purpose: str, session_id: str, masked: str,
                   placeholders: int, by_who: str) -> Dict:
    ts = store._now()
    msha = hashlib.sha256(masked.encode("utf-8")).hexdigest()
    with store._conn(org) as c:
        last = c.execute("SELECT hash FROM egress ORDER BY id DESC LIMIT 1").fetchone()
        prev = last["hash"] if last else "GENESIS"
        raw = "%s|%s|%s|%s|%s|%s" % (prev, purpose, session_id, msha, by_who, ts)
        h = hashlib.sha256(raw.encode("utf-8")).hexdigest()
        cur = c.execute(
            "INSERT INTO egress(prev_hash,hash,purpose,session_id,channel,target,masked_sha,"
            "chars,placeholders,by_who,ts) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
            (prev, h, purpose or "", session_id or "", "blue", "configured_llm", msha,
             len(masked), int(placeholders), by_who or "", ts))
        c.commit()
        row = c.execute("SELECT * FROM egress WHERE id=?", (int(cur.lastrowid),)).fetchone()
    return store._row(row)


def _default_caller(override: Optional[Dict[str, str]] = None):
    from anlangen import llm
    if override:
        if not llm._cfg_with(override).get("key"):
            return None
    elif not llm.available():
        return None
    system = ("你是外贸单证与本地化助手。请求内容已做脱敏，占位符如 <ORG_1>、<AMOUNT_1> 代表敏感值；"
              "请原样保留所有占位符、不要猜测或还原它们，只基于给定内容完成任务。")

    def call(masked: str) -> Optional[str]:
        return llm.chat(masked, system=system, override=override)
    return call


def send(org: str, session_id: str, consent: bool = False, purpose: str = "",
         by_who: str = "", caller: Optional[Callable[[str], Optional[str]]] = None,
         override: Optional[Dict[str, str]] = None) -> Dict:
    """逐次授权后发蓝区。只发脱敏文本；原文映射留本地，回包后本地回填。"""
    if is_airgap():
        out = {"ok": False, "error": "airgap 已开启：蓝区禁用，拒绝外发",
               "blocked": "airgap"}
        out.update(_echo(org))
        return out
    if consent is not True:
        return {"ok": False, "error": "需要逐次明确授权（consent=true）才能外发",
                "blocked": "no_consent"}
    with store._conn(org) as c:
        r = c.execute("SELECT * FROM blue_sessions WHERE id=?", (session_id,)).fetchone()
    if not r:
        return {"ok": False, "error": "没有这个脱敏会话（先调用 preview）"}
    if r["status"] != "preview":
        return {"ok": False, "error": "这个会话已发送过，禁止重复外发；请重新 preview"}
    if caller is None:
        caller = _default_caller(override)
        if caller is None:
            return {"ok": False, "error": "蓝区模型不可用（未配置 ANLANGEN_LLM_KEY 且未带 BYOK Key）；未外发",
                    "blocked": "no_model"}
    mapping = json.loads(r["map_json"] or "{}")
    masked = r["masked"]
    purpose = purpose or (r["purpose"] or "blue_task")
    rec = _append_egress(org, purpose, session_id, masked, len(mapping), by_who)
    with store._conn(org) as c:
        c.execute("UPDATE blue_sessions SET status='sent' WHERE id=?", (session_id,))
        c.commit()
    try:
        reply = caller(masked)
    except Exception as e:  # 外发已发生并留痕，失败如实返回
        return {"ok": False, "error": "蓝区调用异常：%s" % (e,), "egress": rec,
                "note": "外发尝试已写入不可篡改的本地台账"}
    if not reply:
        return {"ok": False, "error": "蓝区模型无返回（可能未配置或调用失败）", "egress": rec}
    return {"ok": True, "result": unmask(str(reply), mapping), "masked_reply": str(reply),
            "egress": rec, "uses_llm": True, "placeholders": len(mapping),
            "note": "只外发了占位符文本；回填在本机完成，本次外发已写入哈希链台账"}


def egress_report(org: str) -> Dict:
    with store._conn(org) as c:
        rows = [store._row(r) for r in c.execute("SELECT * FROM egress ORDER BY id").fetchall()]
    prev = "GENESIS"
    ok = True
    for r in rows:
        raw = "%s|%s|%s|%s|%s|%s" % (r["prev_hash"], r["purpose"], r["session_id"],
                                     r["masked_sha"], r["by_who"], r["ts"])
        if r["prev_hash"] != prev or hashlib.sha256(raw.encode("utf-8")).hexdigest() != r["hash"]:
            ok = False
        prev = r["hash"]
    return {"ok": True, "count": len(rows), "chain_ok": ok, "airgap": is_airgap(),
            "records": rows,
            "head_hash": prev if rows else "GENESIS",
            "note": "每条记录是外发前留痕：只含脱敏文本哈希与元数据，不含原文/原件"}


def zero_egress_proof(org: str) -> Dict:
    """零外发证明：用于红区/airgap 演示，可导出给客户或第三方核对。"""
    rep = egress_report(org)
    if rep["count"] == 0 and rep["chain_ok"]:
        proof = hashlib.sha256(("EMPTY|" + store._slug(org) + "|" + str(rep["airgap"])).encode()).hexdigest()
        return {"ok": True, "zero_egress": True, "airgap": rep["airgap"],
                "egress_count": 0, "proof_sha256": proof, "note": rep["note"]}
    return {"ok": True, "zero_egress": False, "airgap": rep["airgap"],
            "egress_count": rep["count"], "chain_ok": rep["chain_ok"],
            "head_hash": rep["head_hash"], "note": rep["note"]}
