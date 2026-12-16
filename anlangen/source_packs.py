"""各国官方信源包（`data/sources/<ISO国家码>.json`）。

定位：给「外贸多国多语种抓新」提供候选信源底座，不替代员工自己圈的站点。
每个包只收录公开官方域名，导入前仍由引擎 probe + robots 合规检查把关；
本模块只读文件，不发网络请求，不依赖第三方库。
"""
from __future__ import annotations

import json
import os
from typing import Dict, List, Optional

_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                    "data", "sources")

_ALIAS: Dict[str, str] = {
    "usa": "US", "united states": "US", "美国": "US",
    "uk": "GB", "united kingdom": "GB", "britain": "GB", "英国": "GB",
    "germany": "DE", "德国": "DE",
    "france": "FR", "法国": "FR",
    "spain": "ES", "西班牙": "ES",
    "netherlands": "NL", "holland": "NL", "荷兰": "NL",
    "italy": "IT", "意大利": "IT",
    "uae": "AE", "united arab emirates": "AE", "阿联酋": "AE", "迪拜": "AE",
    "saudi arabia": "SA", "ksa": "SA", "沙特": "SA", "沙特阿拉伯": "SA",
    "brazil": "BR", "巴西": "BR",
    "mexico": "MX", "墨西哥": "MX",
    "canada": "CA", "加拿大": "CA",
    "australia": "AU", "澳大利亚": "AU", "澳洲": "AU",
    "japan": "JP", "日本": "JP",
    "korea": "KR", "south korea": "KR", "韩国": "KR",
    "india": "IN", "印度": "IN",
    "vietnam": "VN", "viet nam": "VN", "越南": "VN",
    "turkey": "TR", "turkiye": "TR", "土耳其": "TR",
    "singapore": "SG", "新加坡": "SG",
    "eu": "EU", "european union": "EU", "欧盟": "EU",
}


def _dir() -> str:
    env = (os.environ.get("ANLANGEN_SOURCES_DIR") or "").strip()
    return env or _DIR


def load(country: str) -> Optional[Dict]:
    """按国家码/中文名/英文名读一个信源包；不存在返回 None。"""
    raw = (country or "").strip()
    if not raw:
        return None
    if raw.lower() in _ALIAS:
        code = _ALIAS[raw.lower()]
    elif len(raw) == 2 and raw.isascii():
        code = raw.upper()
    else:
        code = _ALIAS.get(raw, "")
    if not code:
        return None
    path = os.path.join(_dir(), code + ".json")
    if not os.path.isfile(path):
        return None
    try:
        with open(path, encoding="utf-8") as f:
            pack = json.load(f)
    except (OSError, ValueError):
        return None
    if not isinstance(pack, dict) or not isinstance(pack.get("sources"), list):
        return None
    pack.setdefault("country", code)
    return pack


def list_packs() -> List[Dict]:
    """列出所有信源包摘要（不返回完整站点表）。"""
    d = _dir()
    if not os.path.isdir(d):
        return []
    out = []
    for fn in sorted(os.listdir(d)):
        if not fn.endswith(".json"):
            continue
        try:
            with open(os.path.join(d, fn), encoding="utf-8") as f:
                p = json.load(f)
        except (OSError, ValueError):
            continue
        out.append({
            "country": p.get("country") or fn[:-5],
            "country_name_zh": p.get("country_name_zh", ""),
            "languages": p.get("languages", []),
            "source_count": len(p.get("sources") or []),
            "updated_at": p.get("updated_at", ""),
        })
    return out


def resolve_countries(items: List[str]) -> List[str]:
    """把 ['美国','DE','Global'] 归一成可用的国家码列表（未知的丢弃）。"""
    out: List[str] = []
    for x in items or []:
        raw = str(x or "").strip()
        if not raw:
            continue
        if len(raw) == 2 and raw.upper() in [p["country"] for p in list_packs()]:
            code = raw.upper()
        else:
            code = _ALIAS.get(raw.lower(), _ALIAS.get(raw, ""))
        if code and code not in out:
            out.append(code)
    return out


def sources_for(countries: List[str]) -> List[Dict]:
    """合并多个国家包的站点（去重，附 country / country_name_zh）。"""
    merged: List[Dict] = []
    seen = set()
    for c in resolve_countries(countries):
        p = load(c)
        if not p:
            continue
        for s in p.get("sources") or []:
            url = str(s.get("url") or "").strip()
            if not url or url in seen:
                continue
            seen.add(url)
            item = dict(s)
            item["country"] = p.get("country", c)
            item["country_name_zh"] = p.get("country_name_zh", "")
            merged.append(item)
    return merged
