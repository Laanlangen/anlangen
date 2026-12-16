"""匿名使用者身份：能证明「这里真的有一个人在操作」，但不指认他是谁。

问题
----
工作台分发给朋友时没有微信授权登录（要认证 AppID + 备案回调域名，寒假才做）。
于是只剩一个问题：**导航栏里跳来跳去的 ID，能不能当作证据？**

答案取决于它是不是可以随便编。前端自己 Math.random() 出来的 ID，用户清一次
缓存就换一个，别人也能随手伪造，这种数字给企业看等于没有。所以这里做三件事：

1. **服务端签名**：设备号由服务端签发（HMAC-SHA256，密钥只在本机 data/id_secret.txt）。
   之后每个请求带的是签名令牌；改一位就验不过，记一次 tamper 事件。
   → 证明「这条使用记录确实由一个连过本站的真实浏览器产生」，不是手填的字符串。

2. **指纹重连**：设备号会因清缓存/换浏览器而变，所以每次登记同时上报一组
   弱指纹（canvas、时区、语言、屏幕、平台、核数、字体）。同一指纹的不同设备号
   归并到同一个 person（人），看板显示「独立真人 N」而不是「设备 M 台」。
   → 解决「同一个人下次进来 ID 变了，追踪断了」。

3. **隐私底线**：不存原始 IP（只存单向哈希前 8 位，用于判断是否同一网络）、
   不存 UA 全串（截断）、不存任何内容、不做跨站跟踪。指纹只用于本站内归并。
   看板上明写：我们能证明「有一个真人在用」，不能也不会指认他是谁。

能力边界写在文档里：清缓存 + 换设备 + 换网络，会被算成两个人——这是刻意的，
宁可高估人数，也不假装能追踪到人。
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import secrets
from typing import Dict, Optional

_SECRET_CACHE: Dict[str, bytes] = {}
_SECRET_FILE = os.path.join(
    os.environ.get("ANLANGEN_DATA_DIR")
    or os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data"),
    "id_secret.txt")

# 指纹各分量的判别力不同：canvas 最稳，时区/屏幕次之，核数与内存最容易被同型号撞上
WEIGHTS = {"canvas": 3.0, "tz": 2.0, "screen": 2.0, "platform": 2.0,
           "fonts": 1.5, "lang": 1.0, "cores": 1.0, "mem": 1.0}
MATCH_THRESHOLD = 0.72     # 相似度 ≥ 此值视为同一个人


def _secret() -> bytes:
    if _SECRET_CACHE.get("s"):
        return _SECRET_CACHE["s"]
    raw = (os.environ.get("ANLANGEN_ID_SECRET") or "").strip()
    if not raw:
        try:
            if os.path.exists(_SECRET_FILE):
                with open(_SECRET_FILE, encoding="utf-8") as f:
                    raw = f.read().strip()
            if not raw:
                raw = secrets.token_hex(32)
                os.makedirs(os.path.dirname(_SECRET_FILE), exist_ok=True)
                with open(_SECRET_FILE, "w", encoding="utf-8") as f:
                    f.write(raw)
        except Exception:
            raw = secrets.token_hex(32)
    _SECRET_CACHE["s"] = raw.encode("utf-8")
    return _SECRET_CACHE["s"]


def _sig(vid: str) -> str:
    return hmac.new(_secret(), vid.encode("utf-8"), hashlib.sha256).hexdigest()[:16]


def sign(vid: str) -> str:
    """把设备号签成令牌：v1.<id>.<sig>。前端只管存这一串。"""
    vid = (vid or "").strip()
    if not vid:
        return ""
    return f"v1.{vid}.{_sig(vid)}"


def verify(token: str) -> str:
    """验签通过返回设备号；被改过、格式不对、空串都返回 ""。"""
    t = (token or "").strip()
    if not t.startswith("v1."):
        return ""
    mid, _, sig = t[3:].rpartition(".")
    if not mid or not sig:
        return ""
    return mid if secrets.compare_digest(sig, _sig(mid)) else ""


def new_vid() -> str:
    return "v-" + secrets.token_hex(8)


def ip_hint(ip: str) -> str:
    """不存 IP 原文：只留单向哈希的 8 位，用于判断「是否同一出口网络」。"""
    ip = (ip or "").strip()
    if not ip:
        return ""
    return hmac.new(_secret(), ("ip:" + ip).encode("utf-8"), hashlib.sha256).hexdigest()[:8]


def fp_of(fp: Optional[Dict]) -> Dict[str, str]:
    """把前端上报的指纹收敛成固定字段，长度全部截断，防止有人塞大字符串。"""
    fp = fp or {}
    out = {}
    for k in WEIGHTS:
        v = fp.get(k)
        if v is None:
            continue
        out[k] = str(v)[:48]
    return out


def fp_hash(fp: Dict[str, str]) -> str:
    return hashlib.sha256(json.dumps(fp, sort_keys=True, ensure_ascii=False)
                          .encode("utf-8")).hexdigest()[:16]


def compat(a: Dict[str, str], b: Dict[str, str]) -> float:
    """两枚指纹的相似度 0–1：只对双方都有值的分量加权比对。"""
    if not a or not b:
        return 0.0
    total = got = 0.0
    for k, w in WEIGHTS.items():
        if k in a and k in b:
            total += w
            if a[k] == b[k]:
                got += w
    return round(got / total, 3) if total else 0.0


def person_of(fp_hash_value: str) -> str:
    """同一指纹 → 同一个 person 号（不可逆，也不含设备号）。"""
    if not fp_hash_value:
        return ""
    return "p-" + hmac.new(_secret(), ("fp:" + fp_hash_value).encode("utf-8"),
                           hashlib.sha256).hexdigest()[:10]
