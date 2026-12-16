# -*- coding: utf-8 -*-
"""企业规则大脑（一期）命令行：抽取 / 入库 / 查看 / 复核。

用法：
  python tools/brain.py extract <文件> [--org ACME] [--save]
  python tools/brain.py list    --org ACME
  python tools/brain.py show    <doc_id> --org ACME
  python tools/brain.py review  <doc_id> <抽取id> confirm|reject [--value 新值] --org ACME
"""
from __future__ import annotations

import argparse
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from anlangen import docparse  # noqa: E402
from anlangen.brain import rules, store as bstore, trade  # noqa: E402


def _read(path: str):
    with open(path, "rb") as f:
        data = f.read()
    doc, why = docparse.parse_bytes(os.path.basename(path), data)
    if not doc:
        print("解析失败：", why, file=sys.stderr)
        sys.exit(2)
    return doc


def main() -> int:
    ap = argparse.ArgumentParser(description="anlangen 企业规则大脑（一期：零联网、带原文偏移）")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("extract")
    p.add_argument("file")
    p.add_argument("--org", default="")
    p.add_argument("--save", action="store_true", help="存入该企业独立大脑库并返回抽取 id")

    p = sub.add_parser("list")
    p.add_argument("--org", required=True)
    p.add_argument("--limit", type=int, default=20)

    p = sub.add_parser("show")
    p.add_argument("doc_id", type=int)
    p.add_argument("--org", required=True)

    p = sub.add_parser("review")
    p.add_argument("doc_id", type=int)
    p.add_argument("extraction_id", type=int)
    p.add_argument("action", choices=["confirm", "correct", "reject"])
    p.add_argument("--value", default="")
    p.add_argument("--org", required=True)
    p.add_argument("--by", default="cli")

    a = ap.parse_args()
    if a.cmd == "extract":
        doc = _read(a.file)
        if a.save:
            if not a.org:
                print("--save 需要 --org（企业标识）", file=sys.stderr)
                return 2
            got = bstore.extract_doc(a.org, doc["text"], title=doc.get("title") or "",
                                     filename=os.path.basename(a.file), by_label="cli")
            print(json.dumps(got, ensure_ascii=False, indent=1))
        else:
            res = trade.extract(doc["text"])
            res["title"] = doc.get("title") or ""
            res["note"] = "仅抽取，未入库（加 --save --org 才存入企业大脑）"
            print(json.dumps(res, ensure_ascii=False, indent=1))
        return 0
    if a.cmd == "list":
        print(json.dumps({"ok": True, "docs": bstore.list_docs(a.org, a.limit),
                          "summary": bstore.summary(a.org)}, ensure_ascii=False, indent=1))
        return 0
    if a.cmd == "show":
        got = bstore.get_doc(a.org, a.doc_id)
        print(json.dumps(got, ensure_ascii=False, indent=1))
        return 0 if got.get("ok") else 1
    if a.cmd == "review":
        got = bstore.review(a.org, a.doc_id, a.extraction_id, a.action,
                            value=a.value, by_label=a.by)
        print(json.dumps(got, ensure_ascii=False, indent=1))
        return 0 if got.get("ok") else 1
    return 1


if __name__ == "__main__":
    sys.exit(main())
