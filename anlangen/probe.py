"""镜像朝向探测：先按网站特点确定"朝向"，再访问。

优先级：
  1. 页面/站点存在 RSS 链接 -> rss
  2. 存在 sitemap.xml 且含 <lastmod> -> sitemap
  3. 静态 HTML，可条件请求 -> incremental
  4. 强 JS 渲染 / 需登录 -> render / login（标记"需专业扩展层"）

每个判定都返回 evidence（证据），可审计。
"""

from __future__ import annotations

import re
import urllib.request
import urllib.error
from urllib.parse import urlparse, urljoin
from typing import Dict, Tuple

from .config import USER_AGENT, TIMEOUT


def _head_or_get(url: str, timeout: float = TIMEOUT) -> Tuple[int, str, Dict[str, str]]:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = resp.read(200000)
            enc = "utf-8"
            ct = resp.headers.get("Content-Type", "")
            if "gb2312" in ct or "gbk" in ct:
                enc = "gb18030"
            return resp.status, data.decode(enc, "ignore"), dict(resp.headers)
    except urllib.error.HTTPError as e:
        return e.code, "", dict(e.headers)
    except Exception as e:
        return 0, str(e), {}


def probe(url: str, timeout: float = TIMEOUT) -> Dict:
    """探测 URL 的镜像朝向，返回 {orientation, evidence, ok}。"""
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https"):
        return {"orientation": "invalid", "evidence": "仅支持 http/https", "ok": False}

    status, html, headers = _head_or_get(url, timeout)
    if status == 0:
        return {"orientation": "unreachable", "evidence": html, "ok": False}
    if status >= 400:
        return {"orientation": "blocked", "evidence": f"HTTP {status}", "ok": False}

    # 1. RSS 链接
    rss = re.search(
        r'<link[^>]+type=["\']application/(?:rss\+xml|atom\+xml)["\'][^>]+href=["\']([^"\']+)["\']',
        html, re.I)
    if not rss:
        rss = re.search(
            r'href=["\']([^"\']+\.(?:rss|atom|xml))["\']', html, re.I)
    if rss:
        return {"orientation": "rss", "evidence": f"发现 feed: {urljoin(url, rss.group(1))}",
                "ok": True, "feed_url": urljoin(url, rss.group(1))}

    # 2. sitemap
    sm_url = urljoin(f"{parsed.scheme}://{parsed.netloc}", "/sitemap.xml")
    sm_status, sm_body, _ = _head_or_get(sm_url, timeout)
    if sm_status == 200 and "lastmod" in sm_body.lower():
        return {"orientation": "sitemap", "evidence": "sitemap.xml 含 lastmod", "ok": True}

    # 4. JS 渲染 / 登录迹象
    if re.search(r"<title>\s*(?:登录|sign in|login)", html, re.I):
        return {"orientation": "login", "evidence": "检测到登录页，需专业扩展层授权", "ok": True}
    script_ratio = len(re.findall(r"<script", html, re.I)) / max(1, len(re.findall(r"<", html)))
    if "<body" not in html.lower() and script_ratio > 0.05:
        return {"orientation": "render", "evidence": "疑似 JS 渲染，需专业扩展层", "ok": True}

    # 3. 静态增量
    signals = []
    if headers.get("ETag"):
        signals.append("ETag")
    if headers.get("Last-Modified"):
        signals.append("Last-Modified")
    ev = "静态 HTML，" + ("支持条件请求(" + "/".join(signals) + ")" if signals else "用内容哈希增量")
    return {"orientation": "incremental", "evidence": ev, "ok": True}
