"""告警系统（专业层）。

不是有更新就通知——那是噪音。专业版按规则分级告警：
  - 关键词告警：命中高优先级关键词才推
  - 质量门槛：低于质量分阈值的不告警
  - 每日摘要：把当天 A/B 级情报打包成一份摘要
  - 静默时段：夜间不打扰，攒到早上发
  - 分级通知：critical 立即 / normal 进摘要 / low 仅归档
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, time
from typing import Dict, List, Optional

from ..models import Intel


@dataclass
class AlertRule:
    """一条告警规则。"""
    name: str
    keywords: List[str] = field(default_factory=list)      # 命中任一即告警
    min_quality: float = 0.55                              # 质量门槛
    level: str = "normal"                                  # critical / normal / low
    sources: List[str] = field(default_factory=list)       # 限定信源 category，空=全部
    enabled: bool = True

    def matches(self, intel: Intel, quality_score: float) -> bool:
        if not self.enabled:
            return False
        if quality_score < self.min_quality:
            return False
        if self.sources and intel.source not in self.sources:
            return False
        if self.keywords:
            text = " ".join(intel.highlights) + " " + intel.title
            return any(k and k in text for k in self.keywords)
        return True


@dataclass
class Alert:
    intel: Intel
    rule: str
    level: str
    created_at: str


class AlertEngine:
    """专业级告警引擎：分级 + 摘要 + 静默时段。"""

    def __init__(self, quiet_hours: Optional[tuple] = None):
        # quiet_hours: (start_hour, end_hour)，如 (23, 7) 表示 23:00-07:00 静默
        self.quiet_hours = quiet_hours
        self.rules: List[AlertRule] = []
        self.immediate: List[Alert] = []   # 立即推送
        self.digest: List[Alert] = []      # 进每日摘要
        self.archived: List[Alert] = []    # 仅归档

    def add_rule(self, rule: AlertRule) -> None:
        self.rules.append(rule)

    def _in_quiet_hours(self, now: Optional[datetime] = None) -> bool:
        if not self.quiet_hours:
            return False
        now = now or datetime.now()
        start, end = self.quiet_hours
        h = now.hour
        if start <= end:
            return start <= h < end
        return h >= start or h < end  # 跨午夜

    def evaluate(self, intel: Intel, quality_score: float,
                 now: Optional[datetime] = None) -> Optional[Alert]:
        """评估一条情报，返回告警或 None。"""
        for rule in self.rules:
            if rule.matches(intel, quality_score):
                alert = Alert(intel=intel, rule=rule.name, level=rule.level,
                              created_at=(now or datetime.now()).isoformat())
                self._route(alert, now)
                return alert
        # 无规则命中：low 归档
        alert = Alert(intel=intel, rule="默认归档", level="low",
                      created_at=(now or datetime.now()).isoformat())
        self.archived.append(alert)
        return None

    def _route(self, alert: Alert, now: Optional[datetime] = None) -> None:
        if alert.level == "critical":
            # 静默时段内 critical 也立即（可配）：这里选择立即
            self.immediate.append(alert)
        elif alert.level == "normal":
            if self._in_quiet_hours(now):
                self.digest.append(alert)   # 静默期攒到摘要
            else:
                self.immediate.append(alert)
        else:
            self.archived.append(alert)

    def daily_digest(self) -> str:
        """生成每日摘要 Markdown。"""
        lines = ["# anlangen 每日情报摘要", ""]
        lines.append(f"生成时间：{datetime.now().isoformat(timespec='seconds')}")
        lines.append("")
        if not self.digest:
            lines.append("_暂无摘要级情报_")
        for a in self.digest:
            lines.append(f"## [{a.rule}] {a.intel.title}")
            lines.append(f"- 来源：{a.intel.source}")
            lines.append(f"- 时间：{a.intel.publish_time or a.intel.time_source or '未知'}")
            for h in a.intel.highlights:
                lines.append(f"  - {h}")
            lines.append("")
        return "\n".join(lines)

    def stats(self) -> Dict[str, int]:
        return {"immediate": len(self.immediate),
                "digest": len(self.digest),
                "archived": len(self.archived)}
