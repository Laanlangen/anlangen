"""质量评分与分层（专业层）。

专业版不满足于"抓到了"，还要判断"值不值得推给用户"。
四维打分：信源可信度 × 正文密度 × 时效 × 语义新鲜度（与历史快照比）。
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from typing import Dict, List, Optional

from ..models import Article, Intel, Source
from ..config import ALPHA, DECAY_BASE


@dataclass
class QualityBreakdown:
    source_trust: float      # 信源可信度（人工分档 + 层级）
    body_density: float      # 正文密度（正文长度/关键词覆盖）
    freshness: float         # 时效（半衰期衰减）
    semantic_novelty: float  # 语义新鲜度（与历史快照差异）

    def overall(self, weights: Optional[Dict[str, float]] = None) -> float:
        w = weights or {"source_trust": 0.25, "body_density": 0.2,
                        "freshness": 0.35, "semantic_novelty": 0.2}
        return round(
            self.source_trust * w["source_trust"]
            + self.body_density * w["body_density"]
            + self.freshness * w["freshness"]
            + self.semantic_novelty * w["semantic_novelty"], 4)


class QualityScorer:
    """专业级质量分层。核心层只做基础打分，这里做完整四维评估。"""

    # 层级 -> 可信度基线（人为主：用户可调整）
    TIER_TRUST = {"校内": 0.9, "公司内": 0.85, "国内": 0.75, "国际": 0.7, "自定义": 0.6}

    def __init__(self, half_life_days: int = 14):
        self.half_life_days = half_life_days
        self._history: Dict[str, List[str]] = {}  # source_url -> 历史关键词指纹

    def score(self, article: Article, source: Source, keywords: List[str],
              age_days: float = 0.0) -> QualityBreakdown:
        trust = self._source_trust(source)
        density = self._body_density(article, keywords)
        freshness = self._freshness(age_days)
        novelty = self._semantic_novelty(article, source.url)
        return QualityBreakdown(trust, density, freshness, novelty)

    def _source_trust(self, source: Source) -> float:
        return self.TIER_TRUST.get(source.category, 0.6)

    def _body_density(self, article: Article, keywords: List[str]) -> float:
        body = article.body or ""
        if len(body) < 40:
            return 0.0
        # 关键词覆盖率
        hits = sum(1 for k in keywords if k and k in body)
        coverage = hits / max(1, len(keywords))
        # 链接密度惩罚（导航/广告多则密度低）
        link_ratio = len(re.findall(r"https?://", body)) / max(1, len(body) // 100)
        penalty = min(1.0, link_ratio / 5.0)
        return round(min(1.0, 0.5 + 0.5 * coverage) * (1 - 0.3 * penalty), 4)

    def _freshness(self, age_days: float) -> float:
        return round(DECAY_BASE ** (age_days / max(1, self.half_life_days)), 4)

    def _semantic_novelty(self, article: Article, source_url: str) -> float:
        """与历史快照比关键词集合差异：全新内容=1，重复=0。"""
        fp = self._fingerprint(article)
        hist = self._history.setdefault(source_url, [])
        if not hist:
            hist.append(fp)
            return 1.0
        sim = self._jaccard(fp, hist[-1])
        hist.append(fp)
        if len(hist) > 50:
            hist.pop(0)
        return round(1.0 - sim, 4)

    @staticmethod
    def _fingerprint(article: Article) -> set:
        # 中文按 2-gram 粗分，足够做重复检测
        text = re.sub(r"\s+", "", article.title + article.body[:500])
        return {text[i:i + 2] for i in range(len(text) - 1)} or {text}

    @staticmethod
    def _jaccard(a: set, b: set) -> float:
        if not a or not b:
            return 0.0
        return len(a & b) / len(a | b)

    def grade(self, score: float) -> str:
        """质量分层：A 推送 / B 备选 / C 归档 / D 丢弃。"""
        if score >= 0.75:
            return "A-推送"
        if score >= 0.55:
            return "B-备选"
        if score >= 0.35:
            return "C-归档"
        return "D-丢弃"
