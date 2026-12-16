"""企业大脑的存储（一期）：一家企业一个独立 sqlite，复核即标注样本。

隔离：库文件按 org 哈希命名存 ``data/brain/<sha1(org)[:20]>.sqlite``，不同企业之间
没有共享表、共享权重、共享样本。目录可用 ``ANLANGEN_BRAIN_DIR`` 覆盖。
一期不做在线学习，只把「确认 / 更正 / 驳回」原样沉淀为可回溯的样本行，
二期（词典归纳、版式记忆、分类器）直接吃这些行。
"""
from __future__ import annotations

import hashlib
import os
import re
import sqlite3
import threading
from contextlib import contextmanager
from datetime import datetime
from typing import Dict, Iterator, List, Optional

from .rules import ENGINE
from . import trade
from . import learn

_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
_LOCK = threading.Lock()

SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (k TEXT PRIMARY KEY, v TEXT);
CREATE TABLE IF NOT EXISTS docs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    sha256 TEXT NOT NULL UNIQUE,
    title TEXT DEFAULT '',
    filename TEXT DEFAULT '',
    text TEXT DEFAULT '',
    chars INTEGER DEFAULT 0,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS extractions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    doc_id INTEGER NOT NULL,
    field TEXT NOT NULL,
    label TEXT DEFAULT '',
    value TEXT NOT NULL,
    norm TEXT DEFAULT '',
    start INTEGER NOT NULL,
    end INTEGER NOT NULL,
    snippet TEXT DEFAULT '',
    rule_id TEXT NOT NULL,
    conf REAL NOT NULL,
    status TEXT NOT NULL DEFAULT 'review',
    review_value TEXT DEFAULT '',
    review_action TEXT DEFAULT '',
    review_by TEXT DEFAULT '',
    review_at TEXT DEFAULT ''
);
CREATE INDEX IF NOT EXISTS ix_ext_doc ON extractions(doc_id);
CREATE TABLE IF NOT EXISTS reviews (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    doc_id INTEGER NOT NULL,
    extraction_id INTEGER NOT NULL,
    field TEXT NOT NULL,
    action TEXT NOT NULL,
    before_value TEXT DEFAULT '',
    after_value TEXT DEFAULT '',
    rule_id TEXT DEFAULT '',
    by_tid TEXT DEFAULT '',
    by_label TEXT DEFAULT '',
    ts TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    doc_id INTEGER NOT NULL,
    extraction_id INTEGER DEFAULT 0,
    event TEXT NOT NULL,
    field TEXT DEFAULT '',
    layout TEXT DEFAULT '',
    by_tid TEXT DEFAULT '',
    by_label TEXT DEFAULT '',
    ts TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_events_doc ON events(doc_id);
CREATE TABLE IF NOT EXISTS layouts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    fp TEXT NOT NULL,
    skeleton TEXT NOT NULL,
    title TEXT DEFAULT '',
    docs INTEGER DEFAULT 1,
    created_at TEXT NOT NULL,
    seen_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS templates (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    field TEXT NOT NULL,
    label TEXT DEFAULT '',
    left_ctx TEXT NOT NULL,
    right_ctx TEXT NOT NULL,
    kind TEXT DEFAULT 'text',
    hits INTEGER DEFAULT 0,
    confirms INTEGER DEFAULT 0,
    rejections INTEGER DEFAULT 0,
    passive INTEGER DEFAULT 0,
    sample TEXT DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE(field, left_ctx, right_ctx)
);
CREATE TABLE IF NOT EXISTS kv (
    k TEXT PRIMARY KEY,
    v TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS blue_sessions (
    id TEXT PRIMARY KEY,
    masked TEXT NOT NULL,
    map_json TEXT NOT NULL,
    purpose TEXT DEFAULT '',
    status TEXT DEFAULT 'preview',
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS egress (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    prev_hash TEXT NOT NULL,
    hash TEXT NOT NULL,
    purpose TEXT DEFAULT '',
    session_id TEXT DEFAULT '',
    channel TEXT DEFAULT 'blue',
    target TEXT DEFAULT '',
    masked_sha TEXT NOT NULL,
    chars INTEGER DEFAULT 0,
    placeholders INTEGER DEFAULT 0,
    by_who TEXT DEFAULT '',
    ts TEXT NOT NULL
);
"""

# 隐式反馈权重：显式复核 1.0 / -1.0；点开原文对照、连续确认同一版式只是弱信号。
EVENT_WEIGHTS = {"view_source": 0.4, "ignore": -0.2, "confirm_layout": 0.3,
                 "accept_export": 0.5, "confirm": 1.0, "correct": 1.0, "reject": -1.0}


def brain_dir() -> str:
    data_root = os.environ.get("ANLANGEN_DATA_DIR") or os.path.join(_ROOT, "data")
    d = (os.environ.get("ANLANGEN_BRAIN_DIR") or "").strip() or os.path.join(data_root, "brain")
    os.makedirs(d, exist_ok=True)
    return d


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _slug(org: str) -> str:
    return hashlib.sha1((org or "").encode("utf-8")).hexdigest()[:20]


def org_path(org: str) -> str:
    return os.path.join(brain_dir(), _slug(org) + ".sqlite")


@contextmanager
def _conn(org: str) -> Iterator[sqlite3.Connection]:
    if not (org or "").strip():
        raise ValueError("缺少企业标识 org")
    with _LOCK:
        c = sqlite3.connect(org_path(org), timeout=15)
        c.row_factory = sqlite3.Row
        try:
            c.executescript(SCHEMA)
            cols = {r[1] for r in c.execute("PRAGMA table_info(docs)").fetchall()}
            if "text" not in cols:
                c.execute("ALTER TABLE docs ADD COLUMN text TEXT DEFAULT ''")
            tcols = {r[1] for r in c.execute("PRAGMA table_info(templates)").fetchall()}
            if "passive" not in tcols:
                c.execute("ALTER TABLE templates ADD COLUMN passive INTEGER DEFAULT 0")
            c.execute("INSERT OR IGNORE INTO meta(k,v) VALUES('org',?)", (org,))
            c.execute("INSERT OR IGNORE INTO meta(k,v) VALUES('engine',?)", (ENGINE,))
            c.commit()
            yield c
        finally:
            c.close()


def _row(r: sqlite3.Row) -> Dict:
    return dict(r)


def extract_doc(org: str, text: str, title: str = "", filename: str = "",
                by_tid: str = "", by_label: str = "") -> Dict:
    """抽取并入库；同一份正文（sha256）重复提交返回已有结果，不重复建样本。"""
    text = text or ""
    sha = hashlib.sha256(text.encode("utf-8")).hexdigest()
    res = trade.extract(text)
    res = learn.apply_learned(org, text, res)
    with _conn(org) as c:
        old = c.execute("SELECT id, title, filename, chars, created_at FROM docs WHERE sha256=?",
                        (sha,)).fetchone()
        if old:
            doc_id = old["id"]
            reused = True
            # 复核/教学后模板会新增或停用：同正文复跑时刷新派生出的 learned 字段，
            # 不重复建样本，也不动已有人工复核记录（命中同一条就保留原行）。
            prev = c.execute(
                "SELECT id, field, norm, start, end, rule_id FROM extractions "
                "WHERE doc_id=? AND rule_id LIKE 'learned:%'", (doc_id,)).fetchall()
            keep: set = set()
            for h in res["fields"]:
                if not str(h.get("rule_id") or "").startswith("learned:"):
                    continue
                same = None
                for r in prev:
                    if (r["id"] not in keep and r["field"] == h["field"]
                            and r["norm"] == h["norm"] and r["start"] == h["start"]
                            and r["end"] == h["end"] and r["rule_id"] == h["rule_id"]):
                        same = r["id"]
                        break
                if same is not None:
                    keep.add(int(same))
                    # 模板升/降级后，同一份正文复跑时同步该派生字段的待核/自动状态
                    if h["status"] == "auto":
                        c.execute(
                            "UPDATE extractions SET status='auto', conf=MAX(conf, ?) WHERE id=? "
                            "AND status='review' AND (review_action IS NULL OR review_action='')",
                            (float(h["conf"]), int(same)))
                    elif h["status"] == "review":
                        c.execute(
                            "UPDATE extractions SET status='review', conf=MIN(conf, ?) WHERE id=? "
                            "AND status='auto' AND (review_action IS NULL OR review_action='')",
                            (float(h["conf"]), int(same)))
                    continue
                c.execute(
                    "INSERT INTO extractions(doc_id,field,label,value,norm,start,end,snippet,"
                    "rule_id,conf,status) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                    (doc_id, h["field"], h["label"], h["value"], h["norm"],
                     h["start"], h["end"], h["snippet"], h["rule_id"], h["conf"], h["status"]))
            stale = [int(r["id"]) for r in prev if int(r["id"]) not in keep]
            for eid in stale:
                c.execute("DELETE FROM extractions WHERE id=?", (eid,))
            c.commit()
        else:
            cur = c.execute(
                "INSERT INTO docs(sha256,title,filename,text,chars,created_at) "
                "VALUES(?,?,?,?,?,?)",
                (sha, title or "", filename or "", text, len(text), _now()))
            doc_id = cur.lastrowid
            reused = False
            for h in res["fields"]:
                c.execute(
                    "INSERT INTO extractions(doc_id,field,label,value,norm,start,end,snippet,"
                    "rule_id,conf,status) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                    (doc_id, h["field"], h["label"], h["value"], h["norm"],
                     h["start"], h["end"], h["snippet"], h["rule_id"], h["conf"], h["status"]))
            c.commit()
    layout_info = None
    if not reused:
        try:
            layout_info = learn.observe_layout(org, doc_id, text, title or "")
        except Exception:
            layout_info = None
    got = get_doc(org, doc_id)
    got.update({"ok": True, "engine": res["engine"], "uses_llm": False, "egress": "none",
                "sha256": sha, "reused": reused,
                "learned": res.get("learned") or {"used": [], "added": 0},
                "layout": layout_info or {}})
    return got


def list_docs(org: str, limit: int = 50) -> List[Dict]:
    limit = max(1, min(int(limit or 50), 500))
    with _conn(org) as c:
        rows = c.execute(
            "SELECT d.id, d.sha256, d.title, d.filename, d.chars, d.created_at,"
            " COUNT(e.id) AS total,"
            " SUM(CASE WHEN e.status='auto' THEN 1 ELSE 0 END) AS auto,"
            " SUM(CASE WHEN e.status='review' THEN 1 ELSE 0 END) AS review,"
            " SUM(CASE WHEN e.status='confirmed' THEN 1 ELSE 0 END) AS confirmed,"
            " SUM(CASE WHEN e.status='corrected' THEN 1 ELSE 0 END) AS corrected,"
            " SUM(CASE WHEN e.status='rejected' THEN 1 ELSE 0 END) AS rejected"
            " FROM docs d LEFT JOIN extractions e ON e.doc_id=d.id"
            " GROUP BY d.id ORDER BY d.id DESC LIMIT ?", (limit,)).fetchall()
    out = []
    for r in rows:
        d = _row(r)
        for k in ("auto", "review", "confirmed", "corrected", "rejected", "total"):
            d[k] = int(d[k] or 0)
        out.append(d)
    return out


def get_doc(org: str, doc_id: int) -> Dict:
    with _conn(org) as c:
        d = c.execute("SELECT id, sha256, title, filename, chars, created_at FROM docs WHERE id=?",
                      (int(doc_id),)).fetchone()
        if not d:
            return {"ok": False, "error": "没有这份文档（或不属于当前企业）"}
        rows = c.execute("SELECT * FROM extractions WHERE doc_id=? ORDER BY start, id",
                         (int(doc_id),)).fetchall()
    fields = []
    for r in rows:
        x = _row(r)
        x["status"] = _review_status(x)
        fields.append(x)
    doc = _row(d)
    doc.update({"ok": True, "fields": fields, "stats": _stats(fields),
                "brain_isolated": True, "uses_llm": False, "egress": "none"})
    return doc


def _review_status(x: Dict) -> str:
    if x.get("review_action") == "confirm":
        return "confirmed"
    if x.get("review_action") == "correct":
        return "corrected"
    if x.get("review_action") == "reject":
        return "rejected"
    return x.get("status") or "review"


def _stats(fields: List[Dict]) -> Dict:
    st: Dict[str, int] = {}
    for f in fields:
        st[f["status"]] = st.get(f["status"], 0) + 1
    return {"total": len(fields),
            "auto": st.get("auto", 0), "review": st.get("review", 0),
            "confirmed": st.get("confirmed", 0), "corrected": st.get("corrected", 0),
            "rejected": st.get("rejected", 0)}


ACTIONS = {"confirm", "correct", "reject"}


def review(org: str, doc_id: int, extraction_id: int, action: str,
           value: str = "", by_tid: str = "", by_label: str = "") -> Dict:
    """人工复核：confirm 确认 / correct 改成 value / reject 删除。每次都记一行样本。"""
    action = (action or "").strip().lower()
    if action not in ACTIONS:
        return {"ok": False, "error": "action 只能是 confirm / correct / reject"}
    with _conn(org) as c:
        x = c.execute("SELECT * FROM extractions WHERE id=? AND doc_id=?",
                      (int(extraction_id), int(doc_id))).fetchone()
        if not x:
            return {"ok": False, "error": "没有这条抽取结果（或不属于这份文档）"}
        after = x["value"] if action == "confirm" else ""
        if action == "correct":
            after = (value or "").strip()
            if not after:
                return {"ok": False, "error": "correct 需要给出修正后的 value"}
        if action == "reject":
            after = ""
        now = _now()
        c.execute("UPDATE extractions SET status=?, review_value=?, review_action=?, "
                  "review_by=?, review_at=? WHERE id=?",
                  ({"confirm": "auto", "correct": "review", "reject": "review"}[action],
                   after if action == "correct" else "", action,
                   by_label or by_tid or "", now, int(extraction_id)))
        c.execute("INSERT INTO reviews(doc_id,extraction_id,field,action,before_value,"
                  "after_value,rule_id,by_tid,by_label,ts) VALUES(?,?,?,?,?,?,?,?,?,?)",
                  (int(doc_id), int(extraction_id), x["field"], action,
                   x["value"], after, x["rule_id"], by_tid or "", by_label or "", now))
        c.commit()
        row = c.execute("SELECT * FROM extractions WHERE id=?", (int(extraction_id),)).fetchone()
        before_row = _row(x)
    try:
        learn.learn_from_review(org, int(doc_id), before_row, action,
                                after if action == "correct" else (after or x["value"]))
    except Exception:
        pass
    out = _row(row)
    out["status"] = _review_status(out)
    out.update({"ok": True, "action": action, "sample_saved": True,
                "note": "已作为本企业标注样本归档（仅存入本企业独立大脑库）"})
    return out


def accept_doc(org: str, doc_id: int, by_tid: str = "", by_label: str = "") -> Dict:
    """员工正常「采用」一份抽取结果（导出、复制、填入单证），不需要逐条标注。

    采用即弱确认：仍是「待核」的学习模板字段，每被采用一次就给对应模板记一次
    passive（权重 0.5；2 次显式 + 2 次采用，或 6 次采用，才升为自动）。
    规则冲突字段只记事件、不因采用变成结论——有分歧的仍留给人工一眼裁决。
    驳回/更正始终优先于采用。
    """
    now = _now()
    touched: Dict[int, int] = {}
    accepted = learned_pending = 0
    with _conn(org) as c:
        d = c.execute("SELECT id, sha256 FROM docs WHERE id=?", (int(doc_id),)).fetchone()
        if not d:
            return {"ok": False, "error": "没有这份文档（或不属于当前企业）"}
        rows = c.execute(
            "SELECT id, field, status, rule_id, review_action FROM extractions WHERE doc_id=?",
            (int(doc_id),)).fetchall()
        # 同一份抽取结果重复导出/采用不重复计分（防刷分，一个字段最多被动 +0.5）
        seen = {int(x["extraction_id"]) for x in c.execute(
            "SELECT extraction_id FROM events WHERE doc_id=? AND event='accept_export'",
            (int(doc_id),)).fetchall()}
        for r in rows:
            if r["review_action"] == "reject":
                continue
            accepted += 1
            if int(r["id"]) in seen:
                continue
            c.execute(
                "INSERT INTO events(doc_id,extraction_id,event,field,layout,by_tid,by_label,ts)"
                " VALUES(?,?,?,?,?,?,?,?)",
                (int(doc_id), int(r["id"]), "accept_export", r["field"] or "",
                 d["sha256"][:16], by_tid or "", by_label or "", now))
            rid = r["rule_id"] or ""
            if rid.startswith("learned:tpl_") and r["status"] == "review" and not r["review_action"]:
                try:
                    tid = int(rid.split("_")[-1])
                except ValueError:
                    continue
                touched[tid] = touched.get(tid, 0) + 1
                learned_pending += 1
        promoted: List[Dict] = []
        for tid, n in touched.items():
            c.execute("UPDATE templates SET passive=passive+?, updated_at=? WHERE id=?", (n, now, tid))
            t = c.execute("SELECT id, field, label, confirms, rejections, passive FROM templates"
                          " WHERE id=?", (tid,)).fetchone()
            if t and learn.is_promoted(t["confirms"], t["passive"], t["rejections"]):
                promoted.append({"template_id": tid, "field": t["field"],
                                 "confirms": int(t["confirms"]), "passive": int(t["passive"])})
                c.execute(
                    "UPDATE extractions SET status='auto', conf=MAX(conf, 0.9) "
                    "WHERE doc_id=? AND rule_id=? AND status='review' "
                    "AND (review_action IS NULL OR review_action='')",
                    (int(doc_id), "learned:tpl_%d" % tid))
        c.commit()
    return {"ok": True, "doc_id": int(doc_id), "accepted": accepted,
            "learned_pending": learned_pending,
            "templates_touched": [{"template_id": k, "count": v} for k, v in touched.items()],
            "promoted": promoted,
            "note": "已按「采用」记入本企业学习池（弱确认 0.5，不替代显式复核，不会把冲突字段变成结论）"}


def summary(org: str) -> Dict:
    with _conn(org) as c:
        docs = c.execute("SELECT COUNT(*) AS n FROM docs").fetchone()["n"]
        rows = c.execute("SELECT status, COUNT(*) AS n FROM extractions GROUP BY status").fetchall()
        samples = c.execute("SELECT COUNT(*) AS n FROM reviews").fetchone()["n"]
        latest = c.execute("SELECT rule_id, action, before_value, after_value, ts FROM reviews"
                           " ORDER BY id DESC LIMIT 10").fetchall()
    st = {r["status"]: int(r["n"]) for r in rows}
    with _conn(org) as c:
        ev = c.execute("SELECT COUNT(*) AS n FROM events").fetchone()["n"]
    return {"ok": True, "engine": ENGINE, "docs": int(docs), "samples": int(samples),
            "events": int(ev),
            "auto": st.get("auto", 0), "review": st.get("review", 0),
            "recent_reviews": [_row(r) for r in latest],
            "brain": os.path.basename(org_path(org))}


def record_event(org: str, doc_id: int, event: str, extraction_id: int = 0,
                 field: str = "", layout: str = "", by_tid: str = "",
                 by_label: str = "") -> Dict:
    """记一条隐式/弱反馈。只进本企业库，权重低于显式复核，不直接当结论。"""
    event = (event or "").strip().lower()
    if event not in EVENT_WEIGHTS:
        return {"ok": False, "error": "未知事件：%s（可用：%s）" % (
            event, "/".join(sorted(EVENT_WEIGHTS)))}
    with _conn(org) as c:
        d = c.execute("SELECT id, sha256 FROM docs WHERE id=?", (int(doc_id),)).fetchone()
        if not d:
            return {"ok": False, "error": "没有这份文档（或不属于当前企业）"}
        c.execute("INSERT INTO events(doc_id,extraction_id,event,field,layout,by_tid,by_label,ts)"
                  " VALUES(?,?,?,?,?,?,?,?)",
                  (int(doc_id), int(extraction_id or 0), event, field or "",
                   layout or d["sha256"][:16], by_tid or "", by_label or "", _now()))
        c.commit()
    return {"ok": True, "event": event, "weight": EVENT_WEIGHTS[event],
            "note": "已记入本企业学习池（弱信号，仅本地）"}


def learning_signals(org: str, doc_id: Optional[int] = None) -> Dict:
    """给学习池一个可核查的形态：按字段汇总显式/弱信号权重，不黑箱。"""
    q = ("SELECT field, event, COUNT(*) AS n FROM events WHERE field!='' "
         + ("AND doc_id=? " if doc_id is not None else "")
         + "GROUP BY field, event ORDER BY field")
    args = (int(doc_id),) if doc_id is not None else ()
    with _conn(org) as c:
        ev = c.execute(q, args).fetchall()
        rv = c.execute(
            "SELECT field, action, COUNT(*) AS n FROM reviews "
            + ("WHERE doc_id=? " if doc_id is not None else "")
            + "GROUP BY field, action", args).fetchall()
    per: Dict[str, Dict] = {}
    for r in ev:
        per.setdefault(r["field"], {"explicit": 0.0, "implicit": 0.0, "events": {}})["implicit"] += (
            EVENT_WEIGHTS.get(r["event"], 0.0) * int(r["n"]))
        per[r["field"]]["events"][r["event"]] = int(r["n"])
    for r in rv:
        w = {"confirm": 1.0, "correct": 1.0, "reject": -1.0}.get(r["action"], 0.0)
        per.setdefault(r["field"], {"explicit": 0.0, "implicit": 0.0, "events": {}})
        per[r["field"]]["explicit"] += w * int(r["n"])
    return {"ok": True, "signals": per}


_CN_STOP = set("的了和及与或在为是对将把被等其之与该本此这那有也就都而但如若则即等中上下"
               "我们你们他们以及一个一些进行相关通过根据关于由于对于")
_CN_STOP_WORDS = ("本公告", "有关", "相关", "应当", "可以", "按照", "根据", "以及", "或者",
                  "规定", "其他", "进行", "已经", "不得", "不再", "以下", "如下", "上述",
                  "其中", "包括", "同时", "并且", "应该", "需要", "特此公告")


def suggest_terms(text: str, limit: int = 15) -> List[Dict]:
    """领域词候选（无模型、纯统计）：人只需「认领/命名」，不用手写正则。

    三条来源：冒号前的标签短语（表格/公文最常见）、引号里的专有说法、
    在同一篇里反复出现且不是通用虚词的 3–6 字片段（互信息式边界：频次 >=3 且不长于更长同频片段）。
    """
    text = text or ""
    cand: Dict[str, Dict] = {}

    def add(term: str, why: str, n: int = 1):
        term = term.strip()
        if len(term) < 2 or len(term) > 14 or any(c in _CN_STOP for c in term):
            return
        if term in _CN_STOP_WORDS:
            return
        d = cand.setdefault(term, {"term": term, "count": 0, "why": why})
        d["count"] += n

    for m in re.finditer(r"(?m)(?:^|\n)[ \t]*([\u4e00-\u9fa5]{2,12})[ \t]*[:：]", text):
        add(m.group(1), "冒号前标签")
    for m in re.finditer(r'[“"]([\u4e00-\u9fa5]{2,12})[”"]', text):
        add(m.group(1), "引号内说法")
    for m in re.finditer(r"《([^》]{2,20})》", text):
        add(m.group(1), "书名号内文件")

    # 高频 n-gram（限同一行内滑动，避免跨行拼词）
    grams: Dict[str, int] = {}
    for line in text.split("\n"):
        run = re.findall(r"[\u4e00-\u9fa5]{2,}", line)
        for seg in run:
            n = len(seg)
            for size in (3, 4, 5, 6):
                for i in range(0, max(0, n - size + 1)):
                    g = seg[i:i + size]
                    if g in _CN_STOP_WORDS:
                        continue
                    grams[g] = grams.get(g, 0) + 1
    items = [(g, c) for g, c in grams.items() if c >= 3 and g not in _CN_STOP_WORDS]
    items.sort(key=lambda x: (-(x[1] * len(x[0])), x[0]))
    picked: List[str] = []
    def _overlap(a: str, b: str) -> int:
        best = 0
        for i in range(len(a)):
            for j in range(len(a) - i, best, -1):
                if a[i:i + j] in b:
                    best = j
                    break
        return best

    for g, c in items:
        if any(_overlap(g, p) >= 3 for p in picked):   # 与已选片段重合 >=3 字就跳过
            continue
        picked.append(g)
        add(g, "高频片段", c)
        if len(picked) >= limit:
            break

    out = []
    for d in sorted(cand.values(), key=lambda x: (-x["count"], x["term"])):
        pos = text.find(d["term"])
        if pos < 0:
            continue
        out.append({"term": d["term"], "count": d["count"], "why": d["why"],
                    "start": pos, "end": pos + len(d["term"])})
    return out[:limit]


def suggest_for_doc(org: str, doc_id: int, limit: int = 15) -> Dict:
    with _conn(org) as c:
        d = c.execute("SELECT id, text FROM docs WHERE id=?", (int(doc_id),)).fetchone()
    if not d:
        return {"ok": False, "error": "没有这份文档（或不属于当前企业）"}
    text = d["text"] or ""
    # 三路合并：英文单证术语（带中文释义）+ 中文外贸种子词 + 统计候选；
    # 人只认领候选，不需要背词表，也不依赖大模型。
    merged: List[Dict] = []
    seen = set()
    for src, src_cn, items in (
        ("en_term", "英文单证术语", trade.suggest_terms_en(text, limit)),
        ("cn_seed", "外贸种子词", trade.suggest_terms_cn(text, limit)),
        ("stat", "统计候选", suggest_terms(text, limit)),
    ):
        for x in items:
            term = str(x.get("term") or "").strip()
            key = term.lower()
            if not term or key in seen:
                continue
            seen.add(key)
            x = dict(x)
            x["source"] = src
            x["why"] = src_cn + ("·" + str(x.get("why")) if x.get("why") and x["why"] != src_cn else "")
            merged.append(x)
    merged.sort(key=lambda x: (-(int(x.get("count") or 0) * len(str(x.get("term") or ""))),
                               str(x.get("term") or "")))
    return {"ok": True, "doc_id": int(doc_id), "uses_llm": False, "egress": "none",
            "terms": merged[:max(1, int(limit or 15))]}


def export_samples(org: str) -> Dict:
    """导出本企业的标注样本（只属于本企业，不含网络调用）。"""
    with _conn(org) as c:
        rows = c.execute("SELECT doc_id,field,action,before_value,after_value,rule_id,"
                         "by_label,ts FROM reviews ORDER BY id").fetchall()
    return {"schema": "anlangen.brain.samples/1", "engine": ENGINE, "org_hint": _slug(org),
            "samples": [_row(r) for r in rows]}


def reset(org: str) -> bool:
    """仅测试用：清空本企业大脑。"""
    p = org_path(org)
    try:
        os.remove(p)
        return True
    except FileNotFoundError:
        return False
