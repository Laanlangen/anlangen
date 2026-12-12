"""JSON 持久化：源状态（ETag/hash/last_seen）、画像、模板、审计。"""

from __future__ import annotations

import json
import os
from datetime import datetime
from typing import Dict, List

from .config import STORE_FILE, AUDIT_FILE
from .models import Source, Template, Profile


class Store:
    def __init__(self, path: str = STORE_FILE, audit_path: str = AUDIT_FILE):
        self.path = path
        self.audit_path = audit_path
        self._data = self._load()

    def _load(self) -> dict:
        if not os.path.exists(self.path):
            return {"sources": {}, "templates": {}, "profile": {}, "created_at": datetime.now().isoformat()}
        try:
            with open(self.path, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            return {"sources": {}, "templates": {}, "profile": {}}

    def save(self) -> None:
        os.makedirs(os.path.dirname(self.path) or ".", exist_ok=True)
        with open(self.path, "w", encoding="utf-8") as f:
            json.dump(self._data, f, ensure_ascii=False, indent=2)

    # ---- sources ----
    def get_sources(self) -> List[Source]:
        return [Source.from_dict(v) for v in self._data.get("sources", {}).values()]

    def put_source(self, s: Source) -> None:
        self._data.setdefault("sources", {})[s.url] = s.to_dict()
        self.save()

    def remove_source(self, url: str) -> bool:
        removed = self._data.setdefault("sources", {}).pop(url, None)
        if removed is not None:
            self.save()
        return removed is not None

    def get_source(self, url: str) -> Source | None:
        d = self._data.get("sources", {}).get(url)
        return Source.from_dict(d) if d else None

    # ---- templates ----
    def put_template(self, t: Template) -> None:
        self._data.setdefault("templates", {})[t.name] = t.to_dict()
        self.save()

    def get_templates(self) -> List[Template]:
        return [Template.from_dict(v) for v in self._data.get("templates", {}).values()]

    # ---- profile ----
    def put_profile(self, p: Profile) -> None:
        self._data["profile"] = p.to_dict()
        self.save()

    def get_profile(self) -> Profile:
        return Profile.from_dict(self._data.get("profile", {}))

    # ---- audit ----
    def audit(self, record: dict) -> None:
        record["ts"] = datetime.now().isoformat(timespec="seconds")
        os.makedirs(os.path.dirname(self.audit_path) or ".", exist_ok=True)
        with open(self.audit_path, "a", encoding="utf-8") as f:
            f.write(json.dumps(record, ensure_ascii=False) + "\n")

    def read_audit(self, limit: int = 50) -> List[dict]:
        if not os.path.exists(self.audit_path):
            return []
        with open(self.audit_path, "r", encoding="utf-8") as f:
            lines = [l for l in f if l.strip()]
        return [json.loads(l) for l in lines[-limit:]]

    def purge(self) -> None:
        """用户删除自己的数据。"""
        self._data = {"sources": {}, "templates": {}, "profile": {},
                      "purged_at": datetime.now().isoformat()}
        self.save()
