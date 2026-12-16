# -*- coding: utf-8 -*-
"""企业规则大脑命令行：一期抽取 / 复核，二期教学与词典版式，三期分类/关键句/校准，
四期蓝区脱敏授权外发与外发台账。

用法：
  python tools/brain.py extract <文件> [--org ACME] [--save]
  python tools/brain.py list    --org ACME
  python tools/brain.py show    <doc_id> --org ACME
  python tools/brain.py review  <doc_id> <抽取id> confirm|correct|reject [--value 新值] --org ACME

  python tools/brain.py teach   <doc_id> <field> <label> --value 值 --org ACME [--start S --end E]
  python tools/brain.py lexicon --org ACME [--limit 50]
  python tools/brain.py relearn <doc_id> --org ACME

  python tools/brain.py classify train   --org ACME --label 跟单信用证 (--doc-id 3 | --file x.txt | --text "...")
  python tools/brain.py classify predict --org ACME (--doc-id 3 | --file x.txt | --text "...")
  python tools/brain.py sentences --org ACME (--doc-id 3 | --file x.txt) [--top 5]
  python tools/brain.py sentence-feedback <doc_id> <idx> <1|0> --org ACME [--by 张工]
  python tools/brain.py calibration --org ACME [--field lc_amount]
  python tools/brain.py signals --org ACME [--doc-id 3]
  python tools/brain.py suggest <doc_id> --org ACME

  python tools/brain.py blue preview --org ACME (--doc-id 3 | --file x.txt) [--purpose 摘要]
  python tools/brain.py blue send <session_id> --org ACME --consent [--purpose 摘要]
  python tools/brain.py blue status
  python tools/brain.py egress --org ACME

蓝区模型 Key 只从环境变量读取（不放进命令行参数，避免留在历史里）：
  ANLANGEN_LLM_KEY=sk-xxx ANLANGEN_LLM_PROVIDER=deepseek python tools/brain.py blue send ...
"""
from __future__ import annotations

import argparse
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

from anlangen import docparse  # noqa: E402
from anlangen.brain import learn, model, store as bstore, trade, blue  # noqa: E402


def _read(path: str):
    with open(path, "rb") as f:
        data = f.read()
    doc, why = docparse.parse_bytes(os.path.basename(path), data)
    if not doc:
        print("解析失败：", why, file=sys.stderr)
        sys.exit(2)
    return doc


def _doc_row(org: str, doc_id: int):
    with bstore._conn(org) as c:
        r = c.execute("SELECT id, title, filename, text FROM docs WHERE id=?",
                      (int(doc_id),)).fetchone()
    return dict(r) if r else None


def _text_from_args(a, org: str) -> str:
    if getattr(a, "text", None):
        return str(a.text)
    if getattr(a, "file", None):
        return _read(a.file)["text"]
    if getattr(a, "doc_id", None) is not None:
        row = _doc_row(org, int(a.doc_id))
        if not row:
            print("没有这份文档（或不属于该企业）", file=sys.stderr)
            sys.exit(2)
        return row["text"] or ""
    print("需要 --doc-id / --file / --text 之一", file=sys.stderr)
    sys.exit(2)


def _out(obj, code: int = 0) -> int:
    print(json.dumps(obj, ensure_ascii=False, indent=1))
    return code if obj.get("ok", True) else 1


def _add_text_src(p) -> None:
    g = p.add_mutually_exclusive_group(required=True)
    g.add_argument("--doc-id", type=int)
    g.add_argument("--file")
    g.add_argument("--text")


def main() -> int:
    ap = argparse.ArgumentParser(description="anlangen 企业规则大脑（一期至四期）")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("extract", help="抽取（--save 存入企业独立大脑库）")
    p.add_argument("file")
    p.add_argument("--org", default="")
    p.add_argument("--save", action="store_true", help="存入该企业独立大脑库并返回抽取 id")

    p = sub.add_parser("list")
    p.add_argument("--org", required=True)
    p.add_argument("--limit", type=int, default=20)

    p = sub.add_parser("show")
    p.add_argument("doc_id", type=int)
    p.add_argument("--org", required=True)

    p = sub.add_parser("review", help="一期：确认/更正/驳回一条抽取结果")
    p.add_argument("doc_id", type=int)
    p.add_argument("extraction_id", type=int)
    p.add_argument("action", choices=["confirm", "correct", "reject"])
    p.add_argument("--value", default="")
    p.add_argument("--org", required=True)
    p.add_argument("--by", default="cli")

    # ---------- 二期 ----------
    p = sub.add_parser("teach", help="二期：高亮一段并命名新要素 → 归纳锚点模板")
    p.add_argument("doc_id", type=int)
    p.add_argument("field")
    p.add_argument("label")
    p.add_argument("--value", default="")
    p.add_argument("--start", type=int)
    p.add_argument("--end", type=int)
    p.add_argument("--org", required=True)

    p = sub.add_parser("lexicon", help="二期：本企业词典模板与版式记忆")
    p.add_argument("--org", required=True)
    p.add_argument("--limit", type=int, default=50)

    p = sub.add_parser("relearn", help="二期：用已学模板/规则重新抽取某份已入库文档")
    p.add_argument("doc_id", type=int)
    p.add_argument("--org", required=True)

    # ---------- 三期 ----------
    p = sub.add_parser("classify", help="三期：文档类型分类器（训练 / 预测）")
    cs = p.add_subparsers(dest="action", required=True)
    ct = cs.add_parser("train")
    ct.add_argument("--org", required=True)
    ct.add_argument("--label", required=True)
    _add_text_src(ct)
    cp = cs.add_parser("predict")
    cp.add_argument("--org", required=True)
    _add_text_src(cp)

    p = sub.add_parser("sentences", help="三期：关键句打分（带原文偏移）")
    p.add_argument("--org", required=True)
    p.add_argument("--top", type=int, default=5)
    _add_text_src(p)

    p = sub.add_parser("sentence-feedback", help="三期：标记句子重要(1)/不重要(0)")
    p.add_argument("doc_id", type=int)
    p.add_argument("idx", type=int)
    p.add_argument("label", type=int, choices=[0, 1])
    p.add_argument("--org", required=True)
    p.add_argument("--by", default="cli")

    p = sub.add_parser("calibration", help="三期：逐字段置信校准/阈值")
    p.add_argument("--org", required=True)
    p.add_argument("--field", default="")

    p = sub.add_parser("signals", help="一期：学习信号汇总")
    p.add_argument("--org", required=True)
    p.add_argument("--doc-id", type=int)

    p = sub.add_parser("suggest", help="一期：领域词候选")
    p.add_argument("doc_id", type=int)
    p.add_argument("--org", required=True)
    p.add_argument("--limit", type=int, default=15)

    p = sub.add_parser("accept", help="零标注学习：整体采用一份抽取结果（导出/入单证即弱确认）")
    p.add_argument("doc_id", type=int)
    p.add_argument("--org", required=True)
    p.add_argument("--by", default="cli")
    p = sub.add_parser("event", help="一期：记隐式反馈（view_source/ignore/confirm_layout/accept_export）")
    p.add_argument("doc_id", type=int)
    p.add_argument("event")
    p.add_argument("--org", required=True)
    p.add_argument("--field", default="")
    p.add_argument("--id", type=int, default=0)
    p.add_argument("--by", default="cli")

    # ---------- 四期 ----------
    p = sub.add_parser("blue", help="四期：蓝区脱敏预览 / 授权外发 / 状态")
    bs = p.add_subparsers(dest="action", required=True)
    bp = bs.add_parser("preview")
    bp.add_argument("--org", required=True)
    bp.add_argument("--purpose", default="")
    _add_text_src(bp)
    bsend = bs.add_parser("send")
    bsend.add_argument("session_id")
    bsend.add_argument("--org", required=True)
    bsend.add_argument("--consent", action="store_true", required=True,
                       help="逐次明确授权（必须显式给出）")
    bsend.add_argument("--purpose", default="")
    bsend.add_argument("--provider", default="")
    bsend.add_argument("--model", default="")
    bs.add_parser("status")

    p = sub.add_parser("egress", help="四期：外发台账 + 哈希链校验 + 零外发证明")
    p.add_argument("--org", required=True)

    a = ap.parse_args()

    if a.cmd == "extract":
        doc = _read(a.file)
        if a.save:
            if not a.org:
                print("--save 需要 --org（企业标识）", file=sys.stderr)
                return 2
            got = bstore.extract_doc(a.org, doc["text"], title=doc.get("title") or "",
                                     filename=os.path.basename(a.file), by_label="cli")
            return _out(got)
        res = trade.extract(doc["text"])
        res["title"] = doc.get("title") or ""
        res["note"] = "仅抽取，未入库（加 --save --org 才存入企业大脑）"
        return _out(res)

    if a.cmd == "list":
        return _out({"ok": True, "docs": bstore.list_docs(a.org, a.limit),
                     "summary": bstore.summary(a.org)})
    if a.cmd == "show":
        return _out(bstore.get_doc(a.org, a.doc_id))
    if a.cmd == "review":
        return _out(bstore.review(a.org, a.doc_id, a.extraction_id, a.action,
                                  value=a.value, by_label=a.by))

    # ---------- 二期 ----------
    if a.cmd == "teach":
        return _out(learn.teach(a.org, a.doc_id, a.field, a.label, value=a.value,
                                start=a.start, end=a.end))
    if a.cmd == "lexicon":
        lex = learn.lexicon(a.org, a.limit)
        return _out({"ok": True, "lexicon": lex,
                     "layouts": learn.layouts(a.org, a.limit)})
    if a.cmd == "relearn":
        row = _doc_row(a.org, a.doc_id)
        if not row:
            return _out({"ok": False, "error": "没有这份文档（或不属于该企业）"}, 1)
        got = bstore.extract_doc(a.org, row["text"] or "", title=row.get("title") or "",
                                 filename=row.get("filename") or "", by_label="cli-relearn")
        return _out(got)

    # ---------- 三期 ----------
    if a.cmd == "classify":
        text = _text_from_args(a, a.org)
        if a.action == "train":
            return _out(model.train_classifier(a.org, text, a.label))
        return _out(model.predict_classifier(a.org, text))
    if a.cmd == "sentences":
        text = _text_from_args(a, a.org)
        return _out(model.key_sentences(a.org, text, top=a.top))
    if a.cmd == "sentence-feedback":
        return _out(model.feedback_sentence(a.org, a.doc_id, a.idx, a.label, by_label=a.by))
    if a.cmd == "calibration":
        if a.field:
            return _out(model.calibration_report(a.org, a.field))
        return _out(model.accuracy_report(a.org))
    if a.cmd == "accept":
        return _out(bstore.accept_doc(a.org, a.doc_id, by_label=a.by))
    if a.cmd == "signals":
        return _out(bstore.learning_signals(a.org, a.doc_id))
    if a.cmd == "suggest":
        return _out(bstore.suggest_for_doc(a.org, a.doc_id, a.limit))
    if a.cmd == "event":
        return _out(bstore.record_event(a.org, a.doc_id, a.event, extraction_id=a.id,
                                        field=a.field, by_label=a.by))

    # ---------- 四期 ----------
    if a.cmd == "blue":
        if a.action == "status":
            return _out(blue.status())
        if a.action == "preview":
            text = _text_from_args(a, a.org)
            got = blue.preview(a.org, text, purpose=a.purpose)
            return _out(got)
        if a.action == "send":
            override = None
            if a.provider or a.model:
                override = {"provider": a.provider, "model": a.model}
            got = blue.send(a.org, a.session_id, consent=bool(a.consent),
                            purpose=a.purpose, by_who="cli", override=override)
            return _out(got)
    if a.cmd == "egress":
        return _out({"ok": True, "report": blue.egress_report(a.org),
                     "proof": blue.zero_egress_proof(a.org), "status": blue.status()})
    return 1


if __name__ == "__main__":
    sys.exit(main())
