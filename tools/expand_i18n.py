#!/usr/bin/env python
"""外贸多国多语种扩词（一期的核心卖点）：输出 {kw, lang, country} + 国家信源包。

用法（Key 只从环境变量或 Windows 用户级设置读取，不落盘）：
  python tools/expand_i18n.py "想找沙特和阿联酋的建材采购与清关新规" --markets SA,AE
  python tools/expand_i18n.py "巴西光伏组件进口认证" --markets BR --with-sources
  python tools/expand_i18n.py "找欧洲工业阀门经销商" --template 商机 --with-sources

无 Key 或模型失败时退出码 2，不假装输出模型结果。
"""
from __future__ import annotations

import argparse
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from anlangen import llm, source_packs  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser(description="外贸多国多语种扩词 + 国家信源包")
    ap.add_argument("intent", help="自然语言需求")
    ap.add_argument("--markets", default="", help="目标市场，逗号分隔国家码/中文名（如 SA,AE 或 美国,德国）")
    ap.add_argument("--template", default="", help="模板/分类名（如 商机、单证）")
    ap.add_argument("--timeout", type=float, default=30.0)
    ap.add_argument("--with-sources", action="store_true", help="附带对应国家的官方信源包")
    a = ap.parse_args()

    mkts = [x.strip() for x in a.markets.replace("，", ",").split(",") if x.strip()]
    if not llm.available():
        print(json.dumps({"ok": False, "source": "none", "need_llm": True,
                          "error": "未配置模型 Key（ANLANGEN_LLM_KEY）；多语种扩词必须由模型完成，未输出假词"},
                         ensure_ascii=False, indent=2))
        return 2
    items = llm.expand_keywords_i18n(a.intent, a.template, countries=mkts, timeout=a.timeout)
    if not items:
        print(json.dumps({"ok": False, "source": "none",
                          "error": "模型调用失败或返回格式不合规（无有效 {kw,lang,country}）"},
                         ensure_ascii=False, indent=2))
        return 2
    hit = []
    codes = {p["country"] for p in source_packs.list_packs()}
    for x in items:
        if x["country"] in codes and x["country"] not in hit:
            hit.append(x["country"])
    for c in source_packs.resolve_countries(mkts):
        if c not in hit:
            hit.append(c)
    out = {"ok": True, "source": "llm", "model": llm._cfg()["model"],
           "intent": a.intent, "markets": hit, "count": len(items), "keywords": items}
    if a.with_sources:
        out["sources"] = source_packs.sources_for(hit)
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
