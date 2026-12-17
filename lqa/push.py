"""推送到主站：POST /api/library/ingest（契约 v1）。

只做四件事：分批、幂等重试、按错误码决定「停手 / 拆批 / 重试」、汇总结果。
主站不可达时不吞错——调用方要能知道这批没推上去。
"""
from __future__ import annotations

import json
import time
import urllib.error
import urllib.request
from typing import Callable, Dict, List

from . import __version__, config


class PushError(RuntimeError):
    pass


def _send(endpoint: str, token: str, plugin_name: str, version: str,
          docs: List[dict], timeout: float) -> dict:
    payload = {"contract": config.CONTRACT,
               "plugin": {"name": plugin_name, "version": version},
               "docs": docs}
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(
        endpoint.rstrip("/") + "/api/library/ingest", data=data, method="POST",
        headers={"Content-Type": "application/json",
                 "X-Anlangen-Admin": token,
                 "User-Agent": config.UA})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


def push(docs: List[dict], endpoint: str = "", token: str = "",
         plugin_name: str = "anlangen-lqa", version: str = __version__,
         batch: int = config.BATCH, timeout: float = config.TIMEOUT,
         retries: int = 3, sleep: Callable[[float], None] = time.sleep,
         log: Callable[[str], None] = lambda s: None) -> Dict[str, int]:
    ep = (endpoint or config.ENDPOINT).rstrip("/")
    tk = token or config.TOKEN
    if not tk:
        raise PushError("缺少企业令牌：--token 或 ANLANGEN_TOKEN")
    batch = max(1, min(batch, config.MAX_BATCH))
    total = {"added": 0, "updated": 0, "skipped": 0, "batches": 0}
    queue = [docs[i:i + batch] for i in range(0, len(docs), batch)]
    while queue:
        chunk = queue.pop(0)
        if not chunk:
            continue
        attempt = 0
        while True:
            try:
                r = _send(ep, tk, plugin_name, version, chunk, timeout)
                total["added"] += int(r.get("added") or 0)
                total["updated"] += int(r.get("updated") or 0)
                total["skipped"] += int(r.get("skipped") or 0)
                total["batches"] += 1
                log("批次 %d 条 → added %s / updated %s / skipped %s"
                    % (len(chunk), r.get("added"), r.get("updated"), r.get("skipped")))
                break
            except urllib.error.HTTPError as e:
                code = e.code
                body = ""
                try:
                    body = e.read().decode("utf-8", "replace")[:200]
                except Exception:  # noqa: BLE001
                    pass
                if code == 403:
                    raise PushError("令牌无效或已吊销（403）。去 /owner 换一张再推。") from None
                if code == 400:
                    raise PushError("数据被主站判为不合法（400）：%s" % body) from None
                if code == 413:
                    if len(chunk) == 1:
                        raise PushError("单条也超限（413）") from None
                    mid = len(chunk) // 2
                    queue.insert(0, chunk[mid:])
                    queue.insert(0, chunk[:mid])
                    log("413 超限，拆成 %d + %d 重新排队" % (mid, len(chunk) - mid))
                    break
                if code >= 500 and attempt < retries:
                    attempt += 1
                    sleep(0.5 * (2 ** (attempt - 1)))
                    continue
                raise PushError("主站故障 %d（重试 %d 次仍失败）：%s" % (code, retries, body)) from None
            except (urllib.error.URLError, TimeoutError, OSError) as e:
                if attempt < retries:
                    attempt += 1
                    sleep(0.5 * (2 ** (attempt - 1)))
                    continue
                raise PushError("连不上主站 %s：%s" % (ep, e)) from None
    return total
