"""命令行入口。

主站负责抓取+通用解析；本仓库从「解析之后」接手（语言识别 → 翻译 → 术语库 → LQA）。

  # 1) 从主站文档库拉取待本地化文档（推荐：主站已解析入库）
  python -m lqa ingest --from-library --limit 20 --target-lang zh --translator ollama

  # 2) 客户直投文件（不经过主站解析）
  python -m lqa ingest ./客户文件 --tags 客户:ACME,巴西 --target-lang zh

  # 3) 用现有术语库/术语分组质检
  python -m lqa check 原文.pdf 译文.docx --glossary terms.json --term-client ACME

  # 4) 术语库管理
  python -m lqa terms import examples/glossary.csv --file terms.json --group 医疗器械 --client ACME
  python -m lqa terms list --file terms.json
"""
from __future__ import annotations

import argparse
import json
import os
import sys

from . import __version__, config
from . import extract as ex
from . import pull as pull_mod
from . import translate as tr
from .lqa import check_doc, load_glossary, summarize
from .pipeline import build_docs
from .push import PushError, push
from .terms import Termbase
from .tm import TranslationMemory


def _csv(s: str) -> list:
    return [x.strip() for x in (s or "").split(",") if x.strip()]


def _print(obj) -> None:
    print(json.dumps(obj, ensure_ascii=False, indent=2))


def _load_terms(path: str, group: str = "", client: str = "", industry: str = ""):
    """兼容 CSV 与 JSON 术语库。返回 (pairs, forbidden, ambiguous)。"""
    if not path:
        return [], [], []
    if path.lower().endswith(".json"):
        tb = Termbase.load(path)
        return (tb.pairs(group, client, industry),
                tb.forbidden(group, client, industry),
                tb.ambiguous(group, client, industry))
    return load_glossary(path), [], []


def _gather_sources(args):
    """返回 (docs, skipped, from_library_count)。"""
    if args.from_library:
        rows = pull_mod.fetch(args.endpoint, args.token, limit=args.limit,
                              q=args.q, level=args.level)
        docs = pull_mod.to_docs(rows, force=args.force)
        return docs, [], len(rows)
    docs, skipped = ex.collect(args.paths or [])
    return docs, skipped, 0


def cmd_ingest(args) -> int:
    try:
        docs, skipped, pulled = _gather_sources(args)
    except pull_mod.PullError as e:
        print("拉取失败：%s" % e, file=sys.stderr)
        return 3
    glossary, forbidden, ambiguous = _load_terms(
        args.glossary, args.term_group, args.term_client, args.term_industry)
    translator = tr.build(args.translator, model=args.model)
    tm = None
    if getattr(args, "tm", ""):
        tm = TranslationMemory(args.tm, fuzzy=not getattr(args, "no_tm_fuzzy", False),
                               threshold=getattr(args, "tm_threshold", 0.80))
    out, meta = build_docs(docs, target_lang=args.target_lang, translator=translator,
                           glossary=glossary, forbidden=forbidden, ambiguous=ambiguous,
                           level=args.level, tags=_csv(args.tags),
                           tm=tm, tm_client=getattr(args, "tm_client", "") or "")
    if tm is not None:
        tm.save()
    for d in out:
        if args.source and not d.get("source"):
            d["source"] = args.source
    result = {
        "plugin": {"name": args.plugin_name, "version": __version__},
        "from_library": bool(args.from_library),
        "files": len(args.paths or []), "pulled": pulled,
        "parsed": len(docs), "skipped_files": skipped,
        "cache": meta["stats"], "docs": len(out),
    }
    if tm is not None:
        result["tm"] = tm.stats()
        result["tm_run"] = meta["stats"].get("tm", {})
    if args.dry_run or not out:
        result["dry_run"] = True
        result["preview"] = [{"title": d.get("title"), "lang": d.get("lang"),
                              "level": d.get("level"), "tags": d.get("tags", []),
                              "chars": len(d.get("text", ""))} for d in out[:20]]
        if args.report and out:
            with open(args.report, "w", encoding="utf-8") as f:
                json.dump({"summary": result, "detail": meta["detail"]}, f,
                          ensure_ascii=False, indent=2)
        _print(result)
        return 0 if out else 2
    try:
        got = push(out, endpoint=args.endpoint, token=args.token,
                   plugin_name=args.plugin_name, batch=args.batch,
                   log=lambda s: print("· " + s, file=sys.stderr))
    except PushError as e:
        print("推送失败：%s" % e, file=sys.stderr)
        return 3
    result["ingest"] = got
    if args.report:
        with open(args.report, "w", encoding="utf-8") as f:
            json.dump({"summary": result, "detail": meta["detail"]}, f,
                      ensure_ascii=False, indent=2)
        result["report"] = os.path.abspath(args.report)
    _print(result)
    return 0


def cmd_check(args) -> int:
    src_doc, why = ex.extract_file(args.src)
    if not src_doc:
        print("原文解析失败：%s" % why, file=sys.stderr)
        return 2
    tgt_doc, why = ex.extract_file(args.tgt)
    if not tgt_doc:
        print("译文解析失败：%s" % why, file=sys.stderr)
        return 2
    glossary, forbidden, ambiguous = _load_terms(
        args.glossary, args.term_group, args.term_client, args.term_industry)
    fs = check_doc(src_doc.text, tgt_doc.text,
                   src_lang=args.src_lang or src_doc.lang,
                   tgt_lang=args.tgt_lang or tgt_doc.lang,
                   glossary=glossary, forbidden=forbidden, ambiguous=ambiguous)
    out = {"src": args.src, "tgt": args.tgt, "summary": summarize(fs),
           "findings": [f.as_dict() for f in fs]}
    if args.report:
        with open(args.report, "w", encoding="utf-8") as f:
            json.dump(out, f, ensure_ascii=False, indent=2)
        out["report"] = os.path.abspath(args.report)
    _print(out)
    return 0 if not out["summary"].get("error") else 1


def cmd_extract(args) -> int:
    docs, skipped = ex.collect(args.paths)
    _print({"docs": [{"title": d.title, "path": d.path, "chars": len(d.text),
                      "lang": d.lang, "ext": d.ext} for d in docs],
            "skipped": skipped})
    return 0


def cmd_terms(args) -> int:
    path = args.file
    if args.terms_cmd == "list":
        tb = Termbase.load(path)
        rows = [e.as_dict() for e in tb.filter(args.group, args.client, args.industry)]
        _print({"file": os.path.abspath(path), "total": len(tb), "shown": len(rows),
                "groups": tb.groups(), "clients": tb.clients(), "entries": rows[:args.limit]})
        return 0
    if args.terms_cmd == "import":
        if not args.csv or not os.path.exists(args.csv):
            print("需要 --csv 指向存在的 CSV 文件", file=sys.stderr)
            return 2
        tb = Termbase.load(path)
        incoming = Termbase.from_csv(args.csv, group=args.group, client=args.client,
                                     industry=args.industry, source=args.source)
        n = tb.merge(incoming)
        tb.save(path)
        _print({"file": os.path.abspath(path), "imported": n, "total": len(tb),
                "groups": tb.groups(), "clients": tb.clients()})
        return 0
    return 2


def cmd_tm(args) -> int:
    tm = TranslationMemory(args.file)
    if args.tm_cmd == "stats":
        _print(tm.stats())
        return 0
    if args.tm_cmd == "list":
        _print({"file": os.path.abspath(args.file), "total": len(tm.entries),
                "shown": len(tm.list(client=args.client if args.client != "" else None,
                                    limit=args.limit)),
                "entries": tm.list(client=args.client if args.client != "" else None,
                                   limit=args.limit)})
        return 0
    return 2


def _add_term_args(p: argparse.ArgumentParser) -> None:
    p.add_argument("--glossary", default="", help="术语库文件（JSON 或 CSV）")
    p.add_argument("--term-group", default="", help="只取该分组（如 医疗器械）")
    p.add_argument("--term-client", default="", help="只取该客户（无客户归属的通用条目始终生效）")
    p.add_argument("--term-industry", default="", help="只取该行业")


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="lqa", description="anlangen-lqa：外贸本地化文档引擎")
    p.add_argument("--version", action="version", version="anlangen-lqa " + __version__)
    sub = p.add_subparsers(dest="cmd", required=True)

    a = sub.add_parser("ingest", help="从主站文档库拉取（或本地文件）→ 翻译/LQA → 推回")
    a.add_argument("paths", nargs="*")
    a.add_argument("--from-library", action="store_true", help="从主站文档库拉待本地化文档")
    a.add_argument("--limit", type=int, default=50, help="--from-library 时最多取多少条")
    a.add_argument("--q", default="", help="--from-library 时按关键词过滤")
    a.add_argument("--force", action="store_true", help="--from-library 时连已本地化的也再处理")
    a.add_argument("--endpoint", default=config.ENDPOINT)
    a.add_argument("--token", default=config.TOKEN)
    a.add_argument("--plugin-name", default="anlangen-lqa")
    a.add_argument("--level", default="", choices=["", "private", "shared"])
    a.add_argument("--tags", default="", help="逗号分隔，如 政策,巴西")
    a.add_argument("--source", default="", help="发布方/客户名，文档没带时补上")
    a.add_argument("--target-lang", default="", help="要翻译成的语言，如 zh")
    a.add_argument("--translator", default="none", choices=["none", "ollama", "openai"])
    a.add_argument("--model", default="")
    a.add_argument("--batch", type=int, default=config.BATCH)
    a.add_argument("--dry-run", action="store_true")
    a.add_argument("--report", default="", help="把质检明细写成 JSON")
    a.add_argument("--tm", default="", help="翻译记忆 JSON 文件路径（启用后相同段落不再重译）")
    a.add_argument("--tm-client", default="", help="按客户隔离翻译记忆（同术语库的客户名）")
    a.add_argument("--tm-threshold", type=float, default=0.80, help="模糊匹配相似度阈值（0.5-1.0）")
    a.add_argument("--no-tm-fuzzy", action="store_true", help="只接受精确命中，不用模糊匹配")
    _add_term_args(a)
    a.set_defaults(fn=cmd_ingest)

    c = sub.add_parser("check", help="对一份原文和一份译文做 LQA")
    c.add_argument("src")
    c.add_argument("tgt")
    c.add_argument("--src-lang", default="")
    c.add_argument("--tgt-lang", default="")
    c.add_argument("--report", default="")
    _add_term_args(c)
    c.set_defaults(fn=cmd_check)

    e = sub.add_parser("extract", help="只看解析结果，不推送")
    e.add_argument("paths", nargs="+")
    e.set_defaults(fn=cmd_extract)

    t = sub.add_parser("terms", help="术语库管理（按客户/行业分组，带来源与禁用译法）")
    ts = t.add_subparsers(dest="terms_cmd", required=True)
    tl = ts.add_parser("list")
    tl.add_argument("--file", required=True)
    tl.add_argument("--group", default="")
    tl.add_argument("--client", default="")
    tl.add_argument("--industry", default="")
    tl.add_argument("--limit", type=int, default=100)
    tl.set_defaults(fn=cmd_terms)
    ti = ts.add_parser("import", help="把 CSV 导入 JSON 术语库（按分组/客户归档）")
    ti.add_argument("csv")
    ti.add_argument("--file", required=True)
    ti.add_argument("--group", default="")
    ti.add_argument("--client", default="")
    ti.add_argument("--industry", default="")
    ti.add_argument("--source", default="")
    ti.set_defaults(fn=cmd_terms)

    m = sub.add_parser("tm", help="翻译记忆：查看条目与命中统计")
    ms = m.add_subparsers(dest="tm_cmd", required=True)
    mstat = ms.add_parser("stats")
    mstat.add_argument("--file", required=True)
    mstat.set_defaults(fn=cmd_tm)
    mlist = ms.add_parser("list")
    mlist.add_argument("--file", required=True)
    mlist.add_argument("--client", default="")
    mlist.add_argument("--limit", type=int, default=50)
    mlist.set_defaults(fn=cmd_tm)
    return p


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    return args.fn(args)


if __name__ == "__main__":
    raise SystemExit(main())
