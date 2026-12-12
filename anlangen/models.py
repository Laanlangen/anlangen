"""数据模型：全部 dataclass，可 JSON 序列化。"""

from __future__ import annotations

from dataclasses import dataclass, field, asdict
from typing import Any, Dict, List, Optional


@dataclass
class Source:
    """一面"镜子"——用户圈定的网站。

    orientation（朝向）由 probe 探测后写入：
      rss / sitemap / incremental / render / login
    """
    url: str
    category: str = "自定义"          # 校内 / 公司内 / 国内 / 国际 / 自定义
    orientation: str = "auto"         # auto 表示未探测
    check_interval: int = 86400       # 秒，默认一天
    enabled: bool = True

    # 增量发现状态
    etag: str = ""
    last_modified: str = ""
    content_hash: str = ""
    first_seen_articles: List[str] = field(default_factory=list)  # 首日文章基线
    last_seen: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: Dict[str, Any]) -> "Source":
        known = {f for f in cls.__dataclass_fields__}
        return cls(**{k: v for k, v in d.items() if k in known})


@dataclass
class Article:
    """抽取出的干净正文。"""
    title: str
    body: str
    url: str
    publish_time: str = ""            # ISO 字符串，可能为空
    time_source: str = ""             # jsonld / time / pubdate / lastmod / header / crawl
    fetched_at: str = ""
    keywords_hit: List[str] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class Template:
    """重点模板：什么算重点，由人定义。画像只给建议。"""
    name: str
    fields: List[str] = field(default_factory=list)     # 要抽的字段，如 岗位/截止日期
    keywords: List[str] = field(default_factory=list)   # 命中关键词
    description: str = ""

    @staticmethod
    def internship() -> "Template":
        return Template("实习", ["岗位", "地点", "截止日期", "是否留用"],
                        ["实习", "招聘", "校招", "网申", "截止"], "实习信息重点模板")

    @staticmethod
    def business() -> "Template":
        return Template("商机", ["预算", "招标方", "资质要求", "截止时间"],
                        ["招标", "中标", "采购", "预算", "合作"], "中小企业商机模板")

    @staticmethod
    def policy() -> "Template":
        return Template("政策", ["发布机构", "生效时间", "适用对象", "关键数字"],
                        ["政策", "通知", "规划", "补贴", "办法"], "政策动向模板")

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: Dict[str, Any]) -> "Template":
        known = {f for f in cls.__dataclass_fields__}
        return cls(**{k: v for k, v in d.items() if k in known})


@dataclass
class Intel:
    """回流到主体的收获——一条情报卡片。"""
    title: str
    url: str
    source: str
    score: float
    highlights: List[str] = field(default_factory=list)  # 提炼出的重点句
    fields: Dict[str, str] = field(default_factory=dict) # 模板字段 -> 值
    publish_time: str = ""
    time_source: str = ""
    reason: str = ""                   # 为什么被选中（可审计）

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class Profile:
    """用户画像：由课表/工作安排推演 + 浏览行为演化。仅作模板建议。"""
    group_hint: str = ""               # 推演出的群体，如"金融专业找实习的学生"
    keywords: List[str] = field(default_factory=list)
    signals: Dict[str, Any] = field(default_factory=dict)
    updated_at: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: Dict[str, Any]) -> "Profile":
        known = {f for f in cls.__dataclass_fields__}
        return cls(**{k: v for k, v in d.items() if k in known})
