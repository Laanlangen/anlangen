"""画像演化（专业层）。

画像不是一次推演就固定，而是随用户行为演化：
  - 接收/浏览/标记"有用" -> 对应关键词权重上升
  - 长期无互动的关键词 -> 权重衰减（借鉴遗忘曲线）
  - 演化结果反哺重点模板与推荐，但人始终可覆盖
"""

from __future__ import annotations

from datetime import datetime
from typing import Dict, List

from ..models import Profile, Template
from ..config import DECAY_BASE


class ProfileEvolution:
    """专业级画像演化：喜好记忆 + 遗忘衰减。"""

    def __init__(self, half_life_days: int = 30):
        self.half_life_days = half_life_days
        self._weights: Dict[str, float] = {}   # keyword -> weight
        self._last_update: Dict[str, datetime] = {}

    def observe(self, keyword: str, signal: str = "view", now: datetime = None) -> None:
        """观察一次用户行为。signal: view / accept / dismiss。"""
        now = now or datetime.now()
        self._decay_all(now)
        delta = {"view": 0.1, "accept": 0.4, "dismiss": -0.3}.get(signal, 0.0)
        prev = self._weights.get(keyword, 0.5)
        self._weights[keyword] = max(0.0, min(1.0, prev + delta))
        self._last_update[keyword] = now

    def _decay_all(self, now: datetime) -> None:
        for kw, last in list(self._last_update.items()):
            age = (now - last).total_seconds() / 86400
            if age < 0.01:
                continue
            decayed = self._weights[kw] * DECAY_BASE ** (age / self.half_life_days)
            self._weights[kw] = round(decayed, 4)
            self._last_update[kw] = now

    def top_keywords(self, n: int = 10) -> List[tuple]:
        return sorted(self._weights.items(), key=lambda x: -x[1])[:n]

    def apply_to_template(self, template: Template) -> Template:
        """把演化后的高权重关键词并入模板，不删除人定义的字段。"""
        evolved = [kw for kw, w in self.top_keywords(10) if w >= 0.6]
        merged = list(dict.fromkeys(template.keywords + evolved))
        return Template(name=template.name, fields=list(template.fields),
                        keywords=merged,
                        description=template.description + "（含画像演化关键词）")

    def to_profile(self, group_hint: str = "") -> Profile:
        return Profile(group_hint=group_hint,
                       keywords=[kw for kw, _ in self.top_keywords()],
                       signals={"weights": dict(self._weights)},
                       updated_at=datetime.now().isoformat())
