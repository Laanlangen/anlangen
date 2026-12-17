"""把「解析 → 语言识别 → 翻译 → LQA → 归一化」串成一条流水线。

输出两类东西：
  docs      —— 直接能推给 /api/library/ingest 的文档（原文 + 可选译文各一条）
  findings  —— LQA 结果（不进正文；写进 tags，或由调用方导成报告）
"""
from __future__ import annotations

from typing import Dict, List, Optional, Sequence, Tuple

from . import langdetect
from .extract import Doc
from .lqa import Finding, check_doc, summarize
from .translate import Translator, translate_text


def _clean_tags(tags: Sequence[str]) -> List[str]:
    out, seen = [], set()
    for t in tags or []:
        s = str(t).strip()
        if s and s not in seen:
            seen.add(s)
            out.append(s)
    return out


def build_docs(docs: Sequence[Doc], *, target_lang: str = "",
               translator: Optional[Translator] = None,
               glossary: Sequence[Tuple[str, str]] = (),
               forbidden: Sequence[Tuple[str, str]] = (),
               ambiguous: Sequence[Tuple[str, str]] = (),
               level: str = "", tags: Sequence[str] = (),
               tm=None, tm_client: str = "") -> Tuple[List[dict], Dict]:
    """返回 (待推送 docs, 统计与质检明细)。

    tm: TranslationMemory（可选）。传入后没改动的段落直接复用译文，不调模型。
    """
    out: List[dict] = []
    detail: List[dict] = []
    tm_stats = {"tm_exact": 0, "tm_fuzzy": 0, "tm_miss": 0}
    stats = {"docs_in": len(docs), "translated": 0, "lqa_error": 0,
             "lqa_warn": 0, "lqa_info": 0, "skipped": 0}
    tgt = (target_lang or "").strip().lower()
    for d in docs:
        src_lang = d.lang or langdetect.detect(d.text)
        base_tags = _clean_tags(list(d.tags) + list(tags))
        lvl = level if level in ("private", "shared") else (d.level or "private")
        if lvl not in ("private", "shared"):
            lvl = "private"

        # 原文
        orig = {"title": d.title or (d.text[:40] + "…"), "text": d.text,
                "level": lvl, "lang": src_lang}
        if d.url:
            orig["url"] = d.url
        if d.source:
            orig["source"] = d.source
        if d.published_at:
            orig["published_at"] = d.published_at

        if not (tgt and translator):
            if base_tags:
                orig["tags"] = base_tags
            out.append(orig)
            continue

        # 译文
        try:
            tgt_text = translate_text(translator, d.text, src_lang, tgt, glossary,
                                      tm=tm, client=tm_client, stats=tm_stats)
        except Exception as e:  # noqa: BLE001
            stats["skipped"] += 1
            detail.append({"title": d.title, "path": d.path,
                           "error": "翻译失败：%s" % e})
            if base_tags:
                orig["tags"] = base_tags
            out.append(orig)
            continue

        findings: List[Finding] = check_doc(d.text, tgt_text, src_lang=src_lang,
                                            tgt_lang=tgt, glossary=glossary,
                                            forbidden=forbidden, ambiguous=ambiguous)
        cnt = summarize(findings)
        stats["translated"] += 1
        stats["lqa_error"] += cnt.get("error", 0)
        stats["lqa_warn"] += cnt.get("warn", 0)
        stats["lqa_info"] += cnt.get("info", 0)
        detail.append({"title": d.title, "path": d.path, "src_lang": src_lang,
                       "tgt_lang": tgt, "summary": cnt,
                       "findings": [f.as_dict() for f in findings]})

        # LQA 不塞正文：原文那条打标签，译文另起一条（契约建议）
        # 「已本地化」是幂等标记：主站文档库再被拉取时凭它跳过，不会反复翻
        orig["tags"] = _clean_tags(base_tags + ["已本地化"]
                                   + (["LQA:%d" % len(findings)] if findings else []))
        out.append(orig)

        tgt_doc = {"title": "[译文 %s] %s" % (tgt, orig["title"]),
                   "text": tgt_text, "level": lvl, "lang": tgt}
        if d.url:
            tgt_doc["url"] = d.url
        if d.source:
            tgt_doc["source"] = d.source
        if d.published_at:
            tgt_doc["published_at"] = d.published_at
        tgt_tags = _clean_tags(base_tags + ["译文", "原语:%s" % (src_lang or "?"), "目标:%s" % tgt]
                               + (["LQA:%d" % len(findings)] if findings else []))
        if tgt_tags:
            tgt_doc["tags"] = tgt_tags
        out.append(tgt_doc)
    stats["docs_out"] = len(out)
    stats["tm"] = tm_stats
    return out, {"stats": stats, "detail": detail}
