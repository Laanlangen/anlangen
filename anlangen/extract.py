"""正文抽取：专业抽取优先，内置降级。

- 装了 trafilatura（requirements-pro.txt）-> 用它，WCEB F1 0.791，去导航/广告/页脚
- 没装 -> 内置基于 html.parser 的文本密度启发式抽取器，标准库即可运行

同时从 HTML 中提取可信发布时间（JSON-LD / <time> / meta），供时间窗使用。
"""

from __future__ import annotations

import re
from html.parser import HTMLParser
from typing import Dict, List, Optional, Tuple

from .config import MIN_BODY_LEN
from .models import Article

try:
    import trafilatura  # type: ignore
    _HAS_TRAFILATURA = True
except ImportError:
    _HAS_TRAFILATURA = False


class _DensityParser(HTMLParser):
    """内置降级抽取器：按块级标签累计文本密度，取最密集区域。"""

    SKIP = {"script", "style", "nav", "footer", "header", "aside", "form", "noscript"}

    NOISE_CLASSES = {"nav", "sidebar", "side", "ads", "ad", "footer",
                     "header", "menu", "banner", "related", "comment",
                     "navigation", "breadcrumb"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self._skip_tags: List[str] = []   # 栈：被跳过的标签
        self._title_parts: List[str] = []
        self._h1_parts: List[str] = []
        self._in_title = False
        self._in_h1 = False
        self._blocks: List[str] = []
        self._buf: List[str] = []

    def _is_noise(self, attrs) -> bool:
        cls = dict(attrs).get("class", "").lower()
        return any(tok in self.NOISE_CLASSES for tok in cls.split())

    def handle_starttag(self, tag, attrs):
        if tag == "title":
            self._in_title = True
        if tag == "h1":
            self._in_h1 = True
        # 决定是否跳过该标签及其子树
        skip = tag in self.SKIP or self._is_noise(attrs)
        if skip:
            self._skip_tags.append(tag)
        if tag in {"p", "div", "article", "h1", "h2", "h3", "li", "br"}:
            self._flush()

    def handle_endtag(self, tag):
        # 弹出匹配的跳过标签（简单栈匹配：找到最近的同类标签）
        if tag in self.SKIP and tag in self._skip_tags:
            self._skip_tags.remove(tag)
        elif self._skip_tags and self._skip_tags[-1] == tag:
            self._skip_tags.pop()
        elif tag in self._skip_tags:
            self._skip_tags.remove(tag)
        if tag == "title":
            self._in_title = False
        if tag == "h1":
            self._in_h1 = False
        if tag in {"p", "div", "article", "h1", "h2", "h3", "li"}:
            self._flush()

    def handle_data(self, data):
        text = data.strip()
        if not text:
            return
        if self._in_title:
            self._title_parts.append(text)
            return
        if self._skip_tags:
            return
        if self._in_h1:
            self._h1_parts.append(text)
        self._buf.append(text)

    def _flush(self):
        if self._buf:
            block = " ".join(self._buf).strip()
            if block:
                self._blocks.append(block)
            self._buf = []

    def result(self) -> Tuple[str, str]:
        self._flush()
        h1 = " ".join(self._h1_parts).strip()
        page_title = " ".join(self._title_parts).strip()
        title = h1 or page_title
        body = "\n".join(b for b in self._blocks if len(b) >= 8)
        return title, body


def _extract_time(html: str, headers: Dict[str, str]) -> Tuple[str, str]:
    """多来源提取发布时间，按可信度排序。返回 (iso_time, source)。"""
    # 1. JSON-LD datePublished
    m = re.search(r'"datePublished"\s*:\s*"([^"]+)"', html)
    if m:
        return m.group(1), "jsonld"
    # 2. <time datetime="...">
    m = re.search(r'<time[^>]+datetime=["\']([^"\']+)["\']', html, re.I)
    if m:
        return m.group(1), "time"
    # 3. meta article:published_time / pubdate
    m = re.search(r'<meta[^>]+(?:property|name)=["\'](?:article:published_time|pubdate|date)["\'][^>]+content=["\']([^"\']+)["\']', html, re.I)
    if m:
        return m.group(1), "meta"
    # 4. HTTP Last-Modified
    lm = headers.get("Last-Modified", "")
    if lm:
        return lm, "header"
    return "", ""


def _clean(text: str) -> str:
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def extract(html: str, url: str, headers: Optional[Dict[str, str]] = None,
            fetched_at: str = "", keywords: Optional[List[str]] = None) -> Article:
    """从 HTML 抽取正文 + 时间，返回 Article。"""
    headers = headers or {}
    pub_time, time_source = _extract_time(html, headers)
    keywords = keywords or []

    title, body = "", ""
    if _HAS_TRAFILATURA:
        try:
            body = trafilatura.extract(html) or ""
            meta = trafilatura.extract_metadata(html)
            if meta and meta.title:
                title = meta.title
        except Exception:
            body = ""

    if not body or len(body) < MIN_BODY_LEN:
        parser = _DensityParser()
        try:
            parser.feed(html)
        except Exception:
            pass
        t, b = parser.result()
        title = title or t
        body = body if len(body) >= MIN_BODY_LEN else b

    body = _clean(body)
    if not title:
        m = re.search(r"<title[^>]*>(.*?)</title>", html, re.I | re.S)
        title = _clean(m.group(1)) if m else url

    hit = [k for k in keywords if k and k in body]
    return Article(title=title, body=body, url=url,
                   publish_time=pub_time, time_source=time_source,
                   fetched_at=fetched_at, keywords_hit=hit)


def using_pro_extractor() -> bool:
    """当前是否使用专业抽取器（用于自检/展示）。"""
    return _HAS_TRAFILATURA
