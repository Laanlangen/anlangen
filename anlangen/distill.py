"""重点提炼：从正文按模板抽字段 + 生成重点句高亮。

不把全文丢给用户，只提炼：
  - 命中关键词的句子作为 highlights
  - 模板字段的邻域抽取（如"截止日期"后面跟的日期）
  - 去重 + 排序
"""

from __future__ import annotations

import re
from datetime import datetime
from typing import Dict, List, Tuple

from .models import Article, Intel, Source, Template
from .config import TIME_WINDOWS
from . import timefilter


# 字段抽取正则（中文场景常用）
_FIELD_PATTERNS: Dict[str, str] = {
    "岗位": r"(?:岗位|职位|招聘)[:：]?\s*([^\n，,；;。]{2,20})",
    "地点": r"(?:地点|工作地点|城市)[:：]?\s*([^\n，,；;。]{2,20})",
    "截止日期": r"(?:截止|网申截止|投递截止|报名截止)[:：]?(?:日期|时间)?[:：]?\s*(\d{4}[-年/.]\d{1,2}[-月/.]\d{1,2}|\d{1,2}月\d{1,2}日)",
    "是否留用": r"(?:留用|转正)[:：]?\s*([^\n，,；;。]{2,12})",
    "预算": r"(?:预算|最高限价|金额)[:：]?\s*([^\n，,；;。]{2,24})",
    "招标方": r"(?:招标方|采购人|招标单位)[:：]?\s*([^\n，,；;。]{2,24})",
    "资质要求": r"(?:资质|资格要求)[:：]?\s*([^\n，,；;。]{2,30})",
    "发布时间": r"(\d{4}[-年/.]\d{1,2}[-月/.]\d{1,2})",
    "发布机构": r"(?:发布|来源|机构)[:：]?\s*([^\n，,；;。]{2,24})",
    "生效时间": r"(?:生效|施行)[:：]?\s*(\d{4}[-年/.]\d{1,2}[-月/.]\d{1,2})",
    "适用对象": r"(?:适用|面向)[:：]?\s*([^\n，,；;。]{2,24})",
    "关键数字": r"(\d+(?:\.\d+)?\s*(?:亿元|万元|%|个百分点|人|亩))",
}


def _field_values(article: Article, template: Template) -> Dict[str, str]:
    out: Dict[str, str] = {}
    # 只在正文里抽字段，不用 title——避免"招聘"这类词从导航/title 误匹配
    text = article.body
    for f in template.fields:
        pat = _FIELD_PATTERNS.get(f)
        if not pat:
            continue
        m = re.search(pat, text)
        if m:
            value = m.group(1).strip(" ：:-,，。;；\n\t")
            # 过滤明显的噪声值
            if value and not any(n in value for n in ("首页", "关于我们", "网站地图", "版权")):
                out[f] = value
    return out


def _highlights(article: Article, keywords: List[str], limit: int = 3) -> List[str]:
    """取命中关键词的句子作为重点，去重。"""
    sents = re.split(r"[。！？\n]", article.body)
    scored: List[Tuple[int, str]] = []
    seen = set()
    for s in sents:
        s = s.strip()
        if len(s) < 10 or s in seen:
            continue
        seen.add(s)
        hits = sum(1 for k in keywords if k and k in s)
        if hits:
            scored.append((hits, s))
    scored.sort(key=lambda x: -x[0])
    return [s for _, s in scored[:limit]]


def distill(article: Article, source: Source, template: Template,
            keywords: List[str], days: int) -> Tuple[Intel, bool, str]:
    """提炼一条情报。返回 (Intel, 是否时间可信, 判定理由)。"""
    age, trusted = timefilter.age_days(article)
    in_win, time_ok = timefilter.in_window(article, days)
    hl = _highlights(article, keywords or template.keywords)
    fields = _field_values(article, template)

    # 命中相关分：关键词命中句 + 模板字段 + 关键词列表。
    # 诚实说明：这是词面命中统计，不是向量 cos 相似度；
    # 文档 §5.1 的 α·cos 中的 cos 项在此基础层用命中分近似，接入 embedding 后可替换。
    hit_score = min(1.0, len(hl) * 0.2 + len(fields) * 0.1 + len(article.keywords_hit) * 0.1)
    score = timefilter.combined_score(hit_score, age if trusted else None,
                                      timefilter.half_life_for(template.name))

    reason_parts = []
    if trusted:
        reason_parts.append(f"发布时间可信({article.time_source}, {age:.1f}天)")
        if not in_win:
            reason_parts.append("超出时间窗但保留备查")
    else:
        reason_parts.append("时间未知，靠关键词/内容变化判定")
    if hl:
        reason_parts.append(f"命中关键词{len(hl)}句")
    if fields:
        reason_parts.append(f"抽到字段{len(fields)}个")
    reason_parts.append(f"命中相关分{hit_score:.2f}（词面命中，非向量相似度）")

    intel = Intel(
        title=article.title, url=article.url, source=source.category,
        score=score, highlights=hl, fields=fields,
        publish_time=article.publish_time, time_source=article.time_source,
        reason="；".join(reason_parts))
    return intel, trusted, reason_parts[0] if reason_parts else ""
