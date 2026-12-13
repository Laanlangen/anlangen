"""持久化：SQLite 主存储（源状态/画像/模板）+ JSONL 审计流。

为什么从 JSON 文件换成 SQLite：
  - 多线程写入安全（工作台是 ThreadingHTTPServer，多请求并发写同一份 JSON 会互相覆盖）
  - 单条更新只改一行，不用整份重写，229 个信源时写入量大幅下降
  - 支持事务，采集中途崩溃不会留半截文件（原来 JSON 写坏一次就整库丢失）
  - WAL 模式下读不阻塞写，采集跑着时页面照样能查进度

注意能力边界：SQLite 解决的是「同一台机器上重启不丢」。
如果跑在临时磁盘的免费托管上，实例重建仍会丢盘——所以另提供
export_state()/import_state()，把整库导出成一份 JSON 便于备份与迁移。
"""

from __future__ import annotations

import json
import os
import sqlite3
import threading
from datetime import datetime
from typing import Dict, List, Optional

from .config import STORE_FILE, AUDIT_FILE
from .models import Source, Template, Profile

SCHEMA = """
CREATE TABLE IF NOT EXISTS sources (
    url        TEXT PRIMARY KEY,
    category   TEXT,
    enabled    INTEGER DEFAULT 1,
    data       TEXT NOT NULL,
    updated_at TEXT
);
CREATE TABLE IF NOT EXISTS kv (
    k TEXT PRIMARY KEY,
    v TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_sources_category ON sources(category);
"""


class Store:
    def __init__(self, path: Optional[str] = None, audit_path: Optional[str] = None):
        # path 保持旧签名兼容：传入 .json 时自动落到同名 .db
        raw = path or STORE_FILE
        self.db_path = raw[:-5] + ".db" if raw.endswith(".json") else raw
        self.legacy_json = raw
        self.audit_path = audit_path or AUDIT_FILE
        self._lock = threading.RLock()
        os.makedirs(os.path.dirname(self.db_path) or ".", exist_ok=True)
        self._conn = sqlite3.connect(self.db_path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        with self._lock:
            self._conn.executescript(SCHEMA)
            try:
                self._conn.execute("PRAGMA journal_mode=WAL")
            except sqlite3.DatabaseError:
                pass
            self._conn.commit()
        self._migrate_legacy_json()

    # ---------------------------------------------------------------- 迁移
    def _migrate_legacy_json(self) -> None:
        """首次启动时把旧的 store.json 导入 SQLite，导入后改名留档。"""
        if not os.path.exists(self.legacy_json):
            return
        with self._lock:
            cur = self._conn.execute("SELECT COUNT(*) AS c FROM sources")
            if cur.fetchone()["c"] > 0:
                return
        try:
            with open(self.legacy_json, "r", encoding="utf-8") as f:
                data = json.load(f)
        except Exception:
            return
        with self._lock:
            for url, d in (data.get("sources") or {}).items():
                self._conn.execute(
                    "INSERT OR REPLACE INTO sources(url,category,enabled,data,updated_at) VALUES(?,?,?,?,?)",
                    (url, d.get("category", ""), 1 if d.get("enabled", True) else 0,
                     json.dumps(d, ensure_ascii=False), datetime.now().isoformat(timespec="seconds")))
            for k in ("templates", "profile"):
                if k in data:
                    self._conn.execute("INSERT OR REPLACE INTO kv(k,v) VALUES(?,?)",
                                       (k, json.dumps(data[k], ensure_ascii=False)))
            self._conn.commit()
        try:
            os.replace(self.legacy_json, self.legacy_json + ".migrated")
        except OSError:
            pass

    # ---------------------------------------------------------------- sources
    def get_sources(self) -> List[Source]:
        with self._lock:
            rows = self._conn.execute("SELECT data FROM sources ORDER BY rowid").fetchall()
        return [Source.from_dict(json.loads(r["data"])) for r in rows]

    def put_source(self, s: Source) -> None:
        d = s.to_dict()
        with self._lock:
            self._conn.execute(
                "INSERT OR REPLACE INTO sources(url,category,enabled,data,updated_at) VALUES(?,?,?,?,?)",
                (s.url, s.category, 1 if s.enabled else 0,
                 json.dumps(d, ensure_ascii=False), datetime.now().isoformat(timespec="seconds")))
            self._conn.commit()

    def remove_source(self, url: str) -> bool:
        with self._lock:
            cur = self._conn.execute("DELETE FROM sources WHERE url=?", (url,))
            self._conn.commit()
            return cur.rowcount > 0

    def get_source(self, url: str) -> Optional[Source]:
        with self._lock:
            row = self._conn.execute("SELECT data FROM sources WHERE url=?", (url,)).fetchone()
        return Source.from_dict(json.loads(row["data"])) if row else None

    def count_sources(self) -> int:
        with self._lock:
            return self._conn.execute("SELECT COUNT(*) AS c FROM sources").fetchone()["c"]

    # ---------------------------------------------------------------- kv（模板/画像）
    def _kv_get(self, k: str):
        with self._lock:
            row = self._conn.execute("SELECT v FROM kv WHERE k=?", (k,)).fetchone()
        return json.loads(row["v"]) if row else None

    def _kv_put(self, k: str, v) -> None:
        with self._lock:
            self._conn.execute("INSERT OR REPLACE INTO kv(k,v) VALUES(?,?)",
                               (k, json.dumps(v, ensure_ascii=False)))
            self._conn.commit()

    def put_template(self, t: Template) -> None:
        cur = self._kv_get("templates") or {}
        cur[t.name] = t.to_dict()
        self._kv_put("templates", cur)

    def get_templates(self) -> List[Template]:
        return [Template.from_dict(v) for v in (self._kv_get("templates") or {}).values()]

    def put_profile(self, p: Profile) -> None:
        self._kv_put("profile", p.to_dict())

    def get_profile(self) -> Profile:
        return Profile.from_dict(self._kv_get("profile") or {})

    # ---------------------------------------------------------------- 兼容旧调用
    def save(self) -> None:
        """旧代码里到处调用 save()；SQLite 每条写入已即时提交，这里只做 checkpoint。"""
        with self._lock:
            try:
                self._conn.commit()
            except sqlite3.DatabaseError:
                pass

    # ---------------------------------------------------------------- 备份/迁移
    def export_state(self) -> Dict:
        with self._lock:
            rows = self._conn.execute("SELECT data FROM sources ORDER BY rowid").fetchall()
            return {
                "exported_at": datetime.now().isoformat(timespec="seconds"),
                "schema": 2,
                "sources": {json.loads(r["data"])["url"]: json.loads(r["data"]) for r in rows},
                "templates": self._kv_get("templates") or {},
                "profile": self._kv_get("profile") or {},
            }

    def import_state(self, data: Dict) -> int:
        """导入备份，返回写入的信源条数。用于换机器/换平台时的资料搬迁。"""
        n = 0
        with self._lock:
            for url, d in (data.get("sources") or {}).items():
                self._conn.execute(
                    "INSERT OR REPLACE INTO sources(url,category,enabled,data,updated_at) VALUES(?,?,?,?,?)",
                    (url, d.get("category", ""), 1 if d.get("enabled", True) else 0,
                     json.dumps(d, ensure_ascii=False), datetime.now().isoformat(timespec="seconds")))
                n += 1
            if data.get("templates"):
                self._conn.execute("INSERT OR REPLACE INTO kv(k,v) VALUES(?,?)",
                                   ("templates", json.dumps(data["templates"], ensure_ascii=False)))
            if data.get("profile"):
                self._conn.execute("INSERT OR REPLACE INTO kv(k,v) VALUES(?,?)",
                                   ("profile", json.dumps(data["profile"], ensure_ascii=False)))
            self._conn.commit()
        return n

    # ---------------------------------------------------------------- audit（JSONL 追加流）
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
        with self._lock:
            self._conn.execute("DELETE FROM sources")
            self._conn.execute("INSERT OR REPLACE INTO kv(k,v) VALUES(?,?)",
                               ("purged_at", json.dumps(datetime.now().isoformat(timespec="seconds"))))
            self._conn.commit()

    def close(self) -> None:
        with self._lock:
            try:
                self._conn.close()
            except sqlite3.DatabaseError:
                pass

    def __del__(self):
        # 兜底释放文件句柄，避免 Windows 上残留 db-wal 锁
        try:
            self.close()
        except Exception:
            pass
