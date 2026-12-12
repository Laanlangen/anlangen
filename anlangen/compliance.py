"""合规检查：robots.txt / RFC 9309。

RFC 9309 语义：
  2xx -> 解析并遵守
  4xx (Unavailable) -> 规范上"可访问"，但本项目保守记录警告
  5xx (Unreachable) -> 视为完全禁止
"""

from __future__ import annotations

import urllib.robotparser as _urp
from urllib.parse import urlparse, urljoin
from typing import Dict, List, Tuple

from .config import USER_AGENT


class ComplianceResult:
    def __init__(self, allowed: bool, reason: str, crawl_delay: float = 0.0):
        self.allowed = allowed
        self.reason = reason
        self.crawl_delay = crawl_delay

    def __bool__(self) -> bool:
        return self.allowed

    def to_dict(self) -> Dict:
        return {"allowed": self.allowed, "reason": self.reason,
                "crawl_delay": self.crawl_delay}


def check(url: str, timeout: float = 8.0) -> ComplianceResult:
    """检查 robots.txt 是否允许抓取 url，并返回 crawl-delay。"""
    parsed = urlparse(url)
    robots_url = urljoin(f"{parsed.scheme}://{parsed.netloc}", "/robots.txt")

    rp = _urp.RobotFileParser()
    rp.set_url(robots_url)
    try:
        rp.read()
    except Exception as e:
        # 无法获取 robots.txt：RFC 9309 下 5xx 应视为完全禁止；
        # 网络异常保守起见也拒绝并给出警告，交由调用方决定是否覆盖。
        return ComplianceResult(False, f"robots.txt 不可达，保守跳过：{e}")

    try:
        allowed = rp.can_fetch(USER_AGENT, url)
    except Exception as e:
        return ComplianceResult(False, f"robots 解析失败：{e}")

    delay = 0.0
    try:
        cd = rp.crawl_delay(USER_AGENT)
        if cd is not None:
            delay = float(cd)
    except Exception:
        pass

    if not allowed:
        return ComplianceResult(False, "robots.txt 明确 Disallow", delay)
    return ComplianceResult(True, "robots.txt 允许", delay)


def is_internal_only(url: str) -> bool:
    """内部授权模式占位：默认全部按公开处理，不做特殊放行。"""
    return False
