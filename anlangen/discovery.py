"""增量发现：只问"变没变"，不变不下载。

策略：
  1. 先发 HEAD/GET 条件请求，带 ETag / Last-Modified
  2. 服务器回 304 -> 未变，跳过
  3. 回 200 -> 变了，抓正文，更新状态
  4. 拿不到时间戳 -> 用内容哈希 + 首日基线判定
"""

from __future__ import annotations

import hashlib
import urllib.request
import urllib.error
from dataclasses import dataclass
from typing import Dict, Optional, Tuple

from .config import USER_AGENT, TIMEOUT
from .models import Source


@dataclass
class FetchResult:
    changed: bool          # 是否有实质更新
    status: int            # HTTP 状态码
    body: str              # HTML 文本（未变则空）
    headers: Dict[str, str]
    url: str
    reason: str            # 判定理由（可审计）

    def to_dict(self) -> Dict:
        return {"changed": self.changed, "status": self.status,
                "url": self.url, "reason": self.reason,
                "etag": self.headers.get("ETag", ""),
                "last_modified": self.headers.get("Last-Modified", "")}


def _hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8", "ignore")).hexdigest()


def _decode(raw: bytes, headers: Dict[str, str]) -> str:
    ctype = headers.get("Content-Type", "")
    enc = "utf-8"
    if "gb2312" in ctype or "gbk" in ctype:
        enc = "gb18030"
    try:
        return raw.decode(enc, "ignore")
    except Exception:
        return raw.decode("utf-8", "ignore")


def fetch(source: Source, timeout: float = TIMEOUT) -> FetchResult:
    """对单个 Source 做一次增量抓取。"""
    req_headers = {"User-Agent": USER_AGENT, "Accept": "text/html,application/xml,application/rss+xml,*/*"}
    if source.etag:
        req_headers["If-None-Match"] = source.etag
    if source.last_modified:
        req_headers["If-Modified-Since"] = source.last_modified

    req = urllib.request.Request(source.url, headers=req_headers, method="GET")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            status = resp.status
            headers = {k: v for k, v in resp.headers.items()}
            raw = resp.read()
    except urllib.error.HTTPError as e:
        if e.code == 304:
            return FetchResult(False, 304, "", dict(e.headers), source.url, "ETag/Last-Modified 未变（304）")
        return FetchResult(False, e.code, "", dict(e.headers), source.url, f"HTTP 错误 {e.code}")
    except Exception as e:
        return FetchResult(False, 0, "", {}, source.url, f"请求失败：{e}")

    if status != 200:
        return FetchResult(False, status, "", headers, source.url, f"非 200 响应：{status}")

    body = _decode(raw, headers)
    return FetchResult(True, 200, body, headers, source.url, "200 新内容")


def fetch_compare(source: Source, timeout: float = TIMEOUT) -> FetchResult:
    """带增量判定的抓取：条件请求优先，其次内容哈希 + 首日基线。"""
    old_etag = source.etag
    old_lm = source.last_modified
    old_hash = source.content_hash

    result = fetch(source, timeout=timeout)

    if result.status == 304:
        return result
    if result.status != 200:
        return result

    body = result.body
    new_hash = _hash(body)

    # 条件请求可用时：200 本身就代表变了（服务器负责判定）
    has_conditional = bool(old_etag or old_lm)
    if has_conditional:
        result.reason = "ETag/Last-Modified 变化，判定为更新"
    elif not source.first_seen_articles:
        # 首次抓取：建立基线，但同样把当前内容送进提炼链——
        # 否则「第一次跑什么都看不到」，引擎看起来像没工作。
        # 基线只用于后续判定变化，不阻塞首跑产出。
        result.changed = True
        result.reason = "首次抓取，已建基线并提炼当前内容"
    elif old_hash == new_hash:
        result.changed = False
        result.reason = "内容哈希未变，跳过"
    else:
        result.reason = "内容哈希变化，判定为更新"

    # 更新持久化状态
    source.etag = result.headers.get("ETag", old_etag)
    source.last_modified = result.headers.get("Last-Modified", old_lm)
    source.content_hash = new_hash
    if not source.first_seen_articles:
        source.first_seen_articles = ["baseline@" + new_hash[:12]]
    return result
