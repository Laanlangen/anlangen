"""
anlangen.pro - 专业层（高门槛版）

这一层是"专业版"，不是可选装饰：
  - quality.py      质量评分与分层（可信度、密度、去重、语义变化）
  - alerting.py     告警系统（关键词告警、每日摘要、静默时段、分级通知）
  - evolution.py    画像演化（浏览/接收行为记忆、喜好强化、深层挖掘）
  - borrow.py       反客为主（把关键词理解从全网搜迁移到圈定信源内提取）

企业内部授权部署（多租户密钥准入 + HMAC 签名 + 审计哈希链）属于私有交付，
不随本仓库分发；公开版只保留能力说明，见 README「企业内部授权部署」一节。

依赖：部分模块需要 trafilatura / requests（见 requirements-pro.txt）。
核心层 anlangen.* 不依赖本包；不安装本包时核心功能仍完整可跑。
"""

from .quality import QualityScorer
from .alerting import AlertEngine, AlertRule
from .evolution import ProfileEvolution
from .borrow import KeywordBorrow

__all__ = [
    "QualityScorer", "AlertEngine", "AlertRule",
    "ProfileEvolution", "KeywordBorrow",
]
