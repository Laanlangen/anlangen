"""时间窗过滤与半衰期打分。

半衰期档位借鉴记忆科学（见 docs/PRINCIPLES.md）：
  实习 7 天 / 商机 14 天 / 政策 30 天；重要情报 1/3/7/30 天回看。
拿不到发布时间时：不直接丢弃，标记为"时间未知"，用内容变化 + 关键词命中判定。
"""

from __future__ import annotations

from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from typing import List, Optional, Tuple

from .config import ALPHA, DECAY_BASE, HALF_LIFE, TIME_WINDOWS
from .models import Article


def parse_time(s: str) -> Optional[datetime]:
    """尽力解析各种时间格式为 aware datetime。"""
    if not s:
        return None
    s = s.strip()
    # ISO 8601
    try:
        dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
        return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    except Exception:
        pass
    # HTTP date (RFC 1123)
    try:
        dt = parsedate_to_datetime(s)
        return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    except Exception:
        pass
    # 中文日期 YYYY年M月D日
    m = __import__("re").search(r"(\d{4})年(\d{1,2})月(\d{1,2})日", s)
    if m:
        try:
            return datetime(int(m.group(1)), int(m.group(2)), int(m.group(3)),
                            tzinfo=timezone.utc)
        except Exception:
            pass
    return None


def age_days(article: Article, now: Optional[datetime] = None) -> Tuple[float, bool]:
    """返回 (年龄天数, 时间是否可信)。不可信时返回 (inf, False)。"""
    now = now or datetime.now(timezone.utc)
    pub = parse_time(article.publish_time)
    if pub is None:
        fallback = parse_time(article.fetched_at)
        if fallback is None:
            return float("inf"), False
        pub = fallback
    return max(0.0, (now - pub).total_seconds() / 86400), article.time_source != "crawl"


def in_window(article: Article, days: int, now: Optional[datetime] = None) -> Tuple[bool, bool]:
    """是否在时间窗内。返回 (是否在窗内, 时间是否可信)。
    时间不可信时不直接排除——标记出来，交给关键词/内容变化判定。"""
    age, trusted = age_days(article, now)
    if not trusted:
        return True, False          # 时间未知 -> 保留，标注
    return age <= days, True


def decay_score(age: float, half_life_days: int) -> float:
    return DECAY_BASE ** (age / max(1, half_life_days))


def combined_score(semantic: float, age: Optional[float], half_life_days: int) -> float:
    """α·语义相关 + (1-α)·新鲜度衰减。时间未知时只用语义分。"""
    if age is None or age == float("inf"):
        return round(ALPHA * semantic, 4)
    return round(ALPHA * semantic + (1 - ALPHA) * decay_score(age, half_life_days), 4)


def half_life_for(template_name: str) -> int:
    for key, val in HALF_LIFE.items():
        if key in template_name:
            return val
    return HALF_LIFE["默认"]


def review_dates(publish_time: str) -> List[str]:
    """重要情报的回看日期：1/3/7/30 天。"""
    pub = parse_time(publish_time)
    if pub is None:
        return []
    from .config import REVIEW_INTERVALS
    return [(pub + __import__("datetime").timedelta(days=d)).date().isoformat()
            for d in REVIEW_INTERVALS]
