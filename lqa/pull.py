"""从主站文档库取待本地化的文档（主站负责抓取+通用解析，本仓库从解析之后接手）。

接口：GET {endpoint}/api/library/docs?full=1&limit=&q=&level=
只取原文；已经本地化过的（带「译文」「已本地化」标签或标题以 [译文 开头）默认跳过。
"""
from __future__ import annotations

import json
import urllib.error
import urllib.parse
import urllib.request
from typing import Dict, List, Optional

from . import config
from .extract import Doc


class PullError(RuntimeError):
    pass


def _tags(v) -> List[str]:
    if isinstance(v, list):
        return [str(x).strip() for x in v if str(x).strip()]
    return [x.strip() for x in str(v or "").split(",") if x.strip()]


def _is_done(d: Dict) -> bool:
    tags = _tags(d.get("tags"))
    if "译文" in tags or "已本地化" in tags:
        return True
    return str(d.get("title") or "").startswith("[译文")


def fetch(endpoint: str = "", token: str = "", limit: int = 50, q: str = "",
          level: str = "", source: Optional[str] = None,
          timeout: float = config.TIMEOUT) -> List[Dict]:
    ep = (endpoint or config.ENDPOINT).rstrip("/")
    tk = token or config.TOKEN
    if not tk:
        raise PullError("缺少企业令牌：--token 或 ANLANGEN_TOKEN")
    qs = {"limit": str(max(1, min(500, int(limit)))), "full": "1"}
    if q:
        qs["q"] = q
    if level:
        qs["level"] = level
    url = ep + "/api/library/docs?" + urllib.parse.urlencode(qs)
    req = urllib.request.Request(url, headers={
        "X-Anlangen-Admin": tk, "User-Agent": config.UA})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            got = json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        if e.code == 403:
            raise PullError("令牌无效或已吊销（403）") from None
        raise PullError("主站返回 %d" % e.code) from None
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        raise PullError("连不上主站 %s：%s" % (ep, e)) from None
    docs = got.get("docs") or []
    if source is not None:
        docs = [d for d in docs if str(d.get("source") or "") == source]
    return docs


def to_docs(rows: List[Dict], force: bool = False) -> List[Doc]:
    """把接口返回的行转成 extract.Doc，默认跳过已本地化的。"""
    out: List[Doc] = []
    for r in rows:
        if not force and _is_done(r):
            continue
        text = r.get("text") or ""
        if not text.strip():
            continue
        out.append(Doc(title=str(r.get("title") or ""),
                       text=str(text),
                       url=str(r.get("url") or ""),
                       source=str(r.get("source") or ""),
                       lang=str(r.get("lang") or ""),
                       level=str(r.get("level") or "private"),
                       tags=_tags(r.get("tags")),
                       published_at=str(r.get("published_at") or ""),
                       path="library:%s" % (r.get("id") or "?")))
    return out
