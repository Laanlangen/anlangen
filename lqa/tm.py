"""翻译记忆（Translation Memory）：只重译改动的段落。

做法：
  - 以「客户 + 源语言 + 目标语言 + 术语表指纹 + 原文」为键，存原文→译文；
    术语表变了指纹就变，旧译文自动不用（避免拿旧术语的译文冒充新术语）；
  - 精确命中直接用；相近段落（SequenceMatcher ≥ threshold，默认 0.80）模糊命中，
    并记下对不上的那部分 —— 命中记录里带 kind=exact|fuzzy 与相似度，便于审计；
  - 没有 key 或找不到就不编，交给译者重译；译完写回记忆；
  - 同一文件重复处理时，没改动的段落 0 次模型调用。

文件格式：JSON（version 1），可读、可手工删条目。
"""
from __future__ import annotations

import difflib
import hashlib
import json
import os
import re
import time
from typing import Dict, List, Optional, Sequence, Tuple


def glossary_fingerprint(glossary: Sequence[Tuple[str, str]] = ()) -> str:
    items = sorted("%s=>%s" % (a, b) for a, b in (glossary or []))
    return hashlib.sha1("\n".join(items).encode("utf-8")).hexdigest()[:12]


def _key(client: str, src: str, tgt: str, gfp: str, text: str) -> str:
    raw = "\x1f".join([(client or "").strip(), (src or "").strip().lower(),
                       (tgt or "").strip().lower(), gfp or "", text])
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()


_TOKENS = re.compile(r"\d[\d.,]*%?|\{[^}]*\}|%[sdif]|[$€£¥]\s*\d[\d.,]*")


def _tokens(text: str) -> List[str]:
    """数字与占位符：模糊匹配时它们必须一致，否则宁可不复用（避免把旧数字带进新译文）。"""
    return sorted(t.replace(" ", "") for t in _TOKENS.findall(text or ""))


class TranslationMemory:
    def __init__(self, path: str = "", fuzzy: bool = True, threshold: float = 0.80) -> None:
        self.path = path or ""
        self.fuzzy = bool(fuzzy)
        self.threshold = max(0.5, min(1.0, float(threshold)))
        self.entries: Dict[str, dict] = {}
        self.dirty = False
        if self.path and os.path.exists(self.path):
            self.load()

    # ---------- 读写 ----------
    def load(self) -> None:
        if not self.path or not os.path.exists(self.path):
            return
        try:
            with open(self.path, "r", encoding="utf-8") as f:
                obj = json.load(f)
            raw = obj.get("entries") if isinstance(obj, dict) else {}
            self.entries = raw if isinstance(raw, dict) else {}
        except (OSError, ValueError):
            self.entries = {}

    def save(self) -> str:
        if not self.path:
            return ""
        d = os.path.dirname(os.path.abspath(self.path))
        if d and not os.path.isdir(d):
            os.makedirs(d, exist_ok=True)
        tmp = self.path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump({"version": 1, "updated_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
                       "entries": self.entries}, f, ensure_ascii=False, indent=1)
        os.replace(tmp, self.path)
        self.dirty = False
        return self.path

    # ---------- 查 / 写 ----------
    def lookup(self, text: str, src: str, tgt: str, client: str = "",
               gfp: str = "") -> Optional[dict]:
        """返回 {target, kind, score, key} 或 None。"""
        text = text or ""
        k = _key(client, src, tgt, gfp, text)
        hit = self.entries.get(k)
        if hit and hit.get("target"):
            hit["hits"] = int(hit.get("hits", 0)) + 1
            hit["last_used"] = time.strftime("%Y-%m-%dT%H:%M:%S")
            self.dirty = True
            return {"target": hit["target"], "kind": "exact", "score": 1.0, "key": k}
        if not self.fuzzy:
            return None
        best = None
        cl = (client or "").strip()
        s_low, t_low = (src or "").strip().lower(), (tgt or "").strip().lower()
        for ek, e in self.entries.items():
            if not e.get("target"):
                continue
            if (e.get("client") or "") != cl:
                continue
            if (e.get("src") or "") != s_low or (e.get("tgt") or "") != t_low:
                continue
            if (e.get("gfp") or "") != (gfp or ""):
                continue
            cand = e.get("source") or ""
            if not cand:
                continue
            # 数字 / 占位符不一致就不能模糊复用（否则 90 天会被译成 120 天）
            if _tokens(text) != _tokens(cand):
                continue
            # 长度差太多直接跳过，省比对
            la, lb = len(text), len(cand)
            if not la or not lb or abs(la - lb) / max(la, lb) > (1.0 - self.threshold):
                continue
            score = difflib.SequenceMatcher(None, text, cand).ratio()
            if score >= self.threshold and (best is None or score > best[0]):
                best = (score, ek, e)
        if best is None:
            return None
        score, ek, e = best
        e["hits"] = int(e.get("hits", 0)) + 1
        e["last_used"] = time.strftime("%Y-%m-%dT%H:%M:%S")
        self.dirty = True
        return {"target": e["target"], "kind": "fuzzy", "score": round(score, 3),
                "key": ek, "source": e.get("source", "")}

    def store(self, text: str, target: str, src: str, tgt: str, client: str = "",
              gfp: str = "") -> None:
        text = text or ""
        target = (target or "").strip()
        if not text.strip() or not target:
            return
        k = _key(client, src, tgt, gfp, text)
        old = self.entries.get(k, {})
        self.entries[k] = {
            "client": (client or "").strip(),
            "src": (src or "").strip().lower(),
            "tgt": (tgt or "").strip().lower(),
            "gfp": gfp or "",
            "source": text,
            "target": target,
            "hits": int(old.get("hits", 0)),
            "created": old.get("created") or time.strftime("%Y-%m-%dT%H:%M:%S"),
            "last_used": time.strftime("%Y-%m-%dT%H:%M:%S"),
        }
        self.dirty = True

    # ---------- 统计 ----------
    def stats(self) -> Dict:
        by_client: Dict[str, int] = {}
        for e in self.entries.values():
            c = e.get("client") or "(通用)"
            by_client[c] = by_client.get(c, 0) + 1
        return {"file": os.path.abspath(self.path) if self.path else "",
                "entries": len(self.entries), "clients": by_client,
                "fuzzy": self.fuzzy, "threshold": self.threshold}

    def list(self, client: Optional[str] = None, limit: int = 50) -> List[Dict]:
        out: List[Dict] = []
        for e in self.entries.values():
            if client is not None and (e.get("client") or "") != client:
                continue
            out.append({"client": e.get("client", ""), "src": e.get("src", ""),
                        "tgt": e.get("tgt", ""), "source": e.get("source", "")[:120],
                        "target": e.get("target", "")[:120], "hits": e.get("hits", 0)})
        out.sort(key=lambda x: -int(x.get("hits", 0)))
        return out[:max(1, int(limit))]

    def drop_client(self, client: str) -> int:
        cl = (client or "").strip()
        keys = [k for k, e in self.entries.items() if (e.get("client") or "") == cl]
        for k in keys:
            del self.entries[k]
        if keys:
            self.dirty = True
        return len(keys)
