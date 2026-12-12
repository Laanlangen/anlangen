"""
anlangen - 精准情报引擎
圈定你信任的网站，按时间窗发现更新，抽取正文，按你的模板提炼重点。
仅使用 Python 标准库（trafilatura/requests 为可选增强）。
"""

__version__ = "0.1.0"
__author__ = "anlangen contributors"

from .engine import Engine
from .models import Source, Template, Intel, Article, Profile

__all__ = ["Engine", "Source", "Template", "Intel", "Article", "Profile"]
