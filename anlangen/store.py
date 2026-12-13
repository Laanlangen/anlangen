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
from datetime import datetime, timedelta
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
CREATE TABLE IF NOT EXISTS contributions (
    url        TEXT PRIMARY KEY,
    host       TEXT,
    category   TEXT,
    adds       INTEGER DEFAULT 0,
    visitors   INTEGER DEFAULT 0,
    first_seen TEXT,
    last_seen  TEXT,
    note       TEXT,
    merged     INTEGER DEFAULT 0
);
CREATE TABLE IF NOT EXISTS visits (
    vid        TEXT PRIMARY KEY,
    first_seen TEXT,
    last_seen  TEXT,
    hits       INTEGER DEFAULT 0,
    ua         TEXT,
    label      TEXT
);
CREATE TABLE IF NOT EXISTS events (
    id     INTEGER PRIMARY KEY AUTOINCREMENT,
    vid    TEXT,
    ts     TEXT,
    kind   TEXT,
    detail TEXT
);
CREATE TABLE IF NOT EXISTS schedule_blocks (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    weekday    INTEGER NOT NULL,
    start_hour INTEGER NOT NULL,
    end_hour   INTEGER NOT NULL,
    label      TEXT,
    created_at TEXT
);
CREATE TABLE IF NOT EXISTS todos (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    date       TEXT NOT NULL,
    text       TEXT NOT NULL,
    done       INTEGER DEFAULT 0,
    created_at TEXT
);
CREATE TABLE IF NOT EXISTS contribution_visitors (
    url TEXT NOT NULL,
    vid TEXT NOT NULL,
    PRIMARY KEY (url, vid)
);
CREATE TABLE IF NOT EXISTS persons (
    person     TEXT PRIMARY KEY,
    fp         TEXT,
    fp_hash    TEXT,
    ip_hint    TEXT,
    first_seen TEXT,
    last_seen  TEXT,
    vids       INTEGER DEFAULT 0,
    hits       INTEGER DEFAULT 0
);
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
        self._ensure_identity_columns()

    def _ensure_identity_columns(self) -> None:
        """老库补列：身份归并是后加的，不能要求用户重建库。"""
        want = {"person": "TEXT", "fp_hash": "TEXT", "ip_hint": "TEXT", "trust": "TEXT"}
        with self._lock:
            have = {r["name"] for r in self._conn.execute("PRAGMA table_info(visits)").fetchall()}
            for col, typ in want.items():
                if col not in have:
                    self._conn.execute(f"ALTER TABLE visits ADD COLUMN {col} {typ}")
            self._conn.commit()
        self._ensure_owner_columns()

    def _ensure_owner_columns(self) -> None:
        """按人隔离：同一个链接分发给朋友时，各自的信源/日报/日程互不可见。

        owner 是「人」（指纹归并后的 person），不是设备号——换浏览器还是同一份数据。
        老库里已有数据 owner 为空，视为站主自己的，不影响看板。
        """
        with self._lock:
            cols = {r["name"]: dict(r) for r in self._conn.execute(
                "PRAGMA table_info(sources)").fetchall()}
            if "owner" not in cols:
                self._conn.execute("ALTER TABLE sources ADD COLUMN owner TEXT DEFAULT ''")
            # url 原本是主键：两个人加同一个站会互相覆盖。改成 (url, owner) 复合主键。
            if cols.get("url") and cols["url"]["pk"] == 1 and cols.get("owner", {}).get("pk", 0) == 0:
                self._conn.executescript("""
                    CREATE TABLE IF NOT EXISTS sources_new (
                        url        TEXT NOT NULL,
                        owner      TEXT NOT NULL DEFAULT '',
                        category   TEXT,
                        enabled    INTEGER DEFAULT 1,
                        data       TEXT NOT NULL,
                        updated_at TEXT,
                        PRIMARY KEY (url, owner)
                    );
                    INSERT OR IGNORE INTO sources_new(url,owner,category,enabled,data,updated_at)
                        SELECT url, COALESCE(owner,''), category, enabled, data, updated_at FROM sources;
                    DROP TABLE sources;
                    ALTER TABLE sources_new RENAME TO sources;
                """)
            self._conn.execute("CREATE INDEX IF NOT EXISTS idx_sources_owner ON sources(owner)")
            self._conn.commit()
        for table in ("todos", "schedule_blocks"):
            with self._lock:
                have = {r["name"] for r in self._conn.execute(
                    f"PRAGMA table_info({table})").fetchall()}
                if "owner" not in have:
                    self._conn.execute(f"ALTER TABLE {table} ADD COLUMN owner TEXT DEFAULT ''")
                self._conn.commit()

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
    def get_sources(self, owner: Optional[str] = None) -> List[Source]:
        """owner=None：全部（站主视角/导出）；传人：只看这个人的信源。"""
        with self._lock:
            if owner is None:
                rows = self._conn.execute("SELECT data FROM sources ORDER BY rowid").fetchall()
            else:
                rows = self._conn.execute(
                    "SELECT data FROM sources WHERE owner=? ORDER BY rowid", (owner,)).fetchall()
        return [Source.from_dict(json.loads(r["data"])) for r in rows]

    def put_source(self, s: Source, owner: str = "") -> None:
        d = s.to_dict()
        with self._lock:
            self._conn.execute(
                "INSERT OR REPLACE INTO sources(url,category,enabled,data,updated_at,owner) "
                "VALUES(?,?,?,?,?,?)",
                (s.url, s.category, 1 if s.enabled else 0,
                 json.dumps(d, ensure_ascii=False),
                 datetime.now().isoformat(timespec="seconds"), owner or ""))
            self._conn.commit()

    def remove_source(self, url: str, owner: Optional[str] = None) -> bool:
        with self._lock:
            if owner is None:
                cur = self._conn.execute("DELETE FROM sources WHERE url=?", (url,))
            else:
                cur = self._conn.execute("DELETE FROM sources WHERE url=? AND owner=?",
                                         (url, owner))
            self._conn.commit()
            return cur.rowcount > 0

    def person_of(self, vid: str) -> str:
        """设备号 → 人。用于把「同一个人的不同浏览器」落到同一份数据上。"""
        if not vid:
            return ""
        with self._lock:
            row = self._conn.execute("SELECT person FROM visits WHERE vid=?", (vid,)).fetchone()
        return (row["person"] if row else "") or ""

    # --------------------------------------------------- 批量操作（圈定信源）
    def bulk(self, op: str, urls: List[str], owner: Optional[str] = None) -> Dict[str, int]:
        """op = enable / disable / delete。返回受影响条数。"""
        if not urls:
            return {"affected": 0}
        marks = ",".join("?" * len(urls))
        own = "" if owner is None else " AND owner=?"
        extra = [] if owner is None else [owner]
        with self._lock:
            if op == "delete":
                cur = self._conn.execute(
                    f"DELETE FROM sources WHERE url IN ({marks}){own}", list(urls) + extra)
            else:
                enabled = 1 if op == "enable" else 0
                cur = self._conn.execute(
                    f"UPDATE sources SET enabled=?, updated_at=? WHERE url IN ({marks}){own}",
                    [enabled, datetime.now().isoformat(timespec="seconds")] + list(urls) + extra)
            self._conn.commit()
            return {"affected": cur.rowcount}

    # ------------------------------------------- 众包：用户添加网址的热度统计
    def record_contribution(self, url: str, category: str = "", visitor: str = "") -> None:
        """记录一条「用户把某站加入了信源」。只存匿名计数，不存身份信息。"""
        from urllib.parse import urlparse
        host = urlparse(url).netloc.lower()
        now = datetime.now().isoformat(timespec="seconds")
        with self._lock:
            row = self._conn.execute("SELECT adds FROM contributions WHERE url=?", (url,)).fetchone()
            if row is None:
                self._conn.execute(
                    "INSERT INTO contributions(url,host,category,adds,first_seen,last_seen) "
                    "VALUES(?,?,?,1,?,?)", (url, host, category, now, now))
            else:
                self._conn.execute(
                    "UPDATE contributions SET adds=adds+1, last_seen=? WHERE url=?", (now, url))
            if visitor:
                self._conn.execute(
                    "INSERT OR IGNORE INTO contribution_visitors(url,vid) VALUES(?,?)", (url, visitor))
                n = self._conn.execute(
                    "SELECT COUNT(*) AS c FROM contribution_visitors WHERE url=?", (url,)).fetchone()["c"]
                self._conn.execute("UPDATE contributions SET visitors=? WHERE url=?", (n, url))
            self._conn.commit()

    def contributions(self, limit: int = 200) -> List[Dict]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT url,host,category,adds,visitors,first_seen,last_seen,merged "
                "FROM contributions ORDER BY visits_sort DESC LIMIT ?".replace(
                    "visits_sort", "(visitors*3+adds)"), (limit,)).fetchall()
        return [dict(r) for r in rows]

    # --------------------------------------------- 访问登记与动作流水
    def touch_visit(self, vid: str, ua: str = "", path: str = "") -> None:
        """记录一次访问：只存匿名设备号、UA、路径，不存 IP、不存内容。"""
        now = datetime.now().isoformat(timespec="seconds")
        with self._lock:
            row = self._conn.execute("SELECT hits FROM visits WHERE vid=?", (vid,)).fetchone()
            if row is None:
                self._conn.execute(
                    "INSERT INTO visits(vid,first_seen,last_seen,hits,ua,label) VALUES(?,?,?,1,?,?)",
                    (vid, now, now, ua[:120], ""))
            else:
                self._conn.execute(
                    "UPDATE visits SET hits=hits+1, last_seen=? WHERE vid=?", (now, vid))
            if path:
                self._conn.execute(
                    "INSERT INTO events(vid,ts,kind,detail) VALUES(?,?,?,?)",
                    (vid, now, "hit", path[:120]))
            self._conn.commit()

    # --------------------------------------------- 匿名真人归并（签名 + 指纹）
    def touch_identity(self, vid: str, fp: dict, ip_hint_value: str = "",
                       ua: str = "") -> Dict:
        """登记设备号 + 指纹：能归并就归并到同一个人，归并不了就新开一个人。

        返回 {person, matched, compat, devices}，前端不需要关心细节。
        """
        from . import identity
        f = identity.fp_of(fp)
        fh = identity.fp_hash(f)
        now = datetime.now().isoformat(timespec="seconds")
        with self._lock:
            row = self._conn.execute("SELECT person FROM visits WHERE vid=?", (vid,)).fetchone()
            person = (row["person"] if row else "") or ""
            matched, score = False, 0.0
            if not person and fh:
                cand = self._conn.execute(
                    "SELECT person,fp FROM persons ORDER BY last_seen DESC LIMIT 400").fetchall()
                for r in cand:
                    try:
                        other = json.loads(r["fp"] or "{}")
                    except (TypeError, ValueError):
                        other = {}
                    s = identity.compat(f, other)
                    if s > score:
                        score, best = s, r["person"]
                        if s >= identity.MATCH_THRESHOLD:
                            person, matched = best, True
            if not person:
                person = identity.person_of(fh or vid)
            self._conn.execute(
                "INSERT OR IGNORE INTO visits(vid,first_seen,last_seen,hits,ua,label) "
                "VALUES(?,?,?,0,?,?)", (vid, now, now, ua[:120], ""))
            self._conn.execute(
                "UPDATE visits SET person=?, fp_hash=?, ip_hint=?, trust=?, last_seen=? WHERE vid=?",
                (person, fh, ip_hint_value[:16], "sig", now, vid))
            agg = self._conn.execute(
                "SELECT COUNT(*) v, COALESCE(SUM(hits),0) h FROM visits WHERE person=?",
                (person,)).fetchone()
            ex = self._conn.execute("SELECT person FROM persons WHERE person=?", (person,)).fetchone()
            payload = (json.dumps(f, ensure_ascii=False), fh, ip_hint_value[:16], now,
                       agg["v"], agg["h"])
            if ex:
                self._conn.execute(
                    "UPDATE persons SET fp=?, fp_hash=?, ip_hint=?, last_seen=?, vids=?, hits=? "
                    "WHERE person=?", payload + (person,))
            else:
                self._conn.execute(
                    "INSERT INTO persons(person,fp,fp_hash,ip_hint,first_seen,last_seen,vids,hits) "
                    "VALUES(?,?,?,?,?,?,?,?)",
                    (person, payload[0], payload[1], payload[2], now, payload[3],
                     payload[4], payload[5]))
            self._conn.commit()
        return {"person": person, "matched": matched, "compat": round(score, 3),
                "devices": agg["v"] if person else 0}

    def identity_stats(self) -> Dict:
        with self._lock:
            q = self._conn.execute
            persons = q("SELECT COUNT(DISTINCT person) c FROM visits "
                        "WHERE COALESCE(person,'')<>''").fetchone()["c"]
            devices = q("SELECT COUNT(*) c FROM visits "
                        "WHERE COALESCE(person,'')<>'' AND vid<>'anon'").fetchone()["c"]
            merged = q("SELECT COUNT(*) c FROM (SELECT person FROM visits "
                       "WHERE COALESCE(person,'')<>'' AND vid<>'anon' "
                       "GROUP BY person HAVING COUNT(*)>1)").fetchone()["c"]
            sig = q("SELECT COUNT(*) c FROM visits WHERE trust='sig' AND vid<>'anon'").fetchone()["c"]
            legacy = q("SELECT COUNT(*) c FROM visits "
                       "WHERE COALESCE(trust,'')<>'sig' AND vid<>'anon'").fetchone()["c"]
            net = q("SELECT COUNT(DISTINCT ip_hint) c FROM visits "
                    "WHERE COALESCE(ip_hint,'')<>'' AND vid<>'anon'").fetchone()["c"]
            tamper = q("SELECT COUNT(*) c FROM events WHERE kind='id_tamper'").fetchone()["c"]
        return {"persons": persons, "devices": devices, "merged": merged,
                "signed": sig, "legacy": legacy, "networks": net, "tamper": tamper,
                "per_person": round(devices / persons, 2) if persons else 0}

    def log_event(self, vid: str, kind: str, detail: str = "") -> None:
        with self._lock:
            self._conn.execute(
                "INSERT INTO events(vid,ts,kind,detail) VALUES(?,?,?,?)",
                (vid, datetime.now().isoformat(timespec="seconds"), kind[:40], detail[:200]))
            self._conn.commit()

    def usage(self, days: int = 7) -> Dict:
        """站主视角的使用统计：多少人来过、谁在用、做了些什么动作。"""
        with self._lock:
            visits = self._conn.execute(
                "SELECT vid,first_seen,last_seen,hits,ua,label FROM visits "
                "ORDER BY last_seen DESC LIMIT 200").fetchall()
            n_visits = self._conn.execute("SELECT COUNT(*) c FROM visits").fetchone()["c"]
            ev = self._conn.execute(
                "SELECT kind, COUNT(*) c FROM events GROUP BY kind ORDER BY c DESC").fetchall()
            daily = self._conn.execute(
                "SELECT substr(ts,1,10) d, COUNT(DISTINCT vid) v, COUNT(*) e FROM events "
                "GROUP BY d ORDER BY d DESC LIMIT ?", (days,)).fetchall()
            recent = self._conn.execute(
                "SELECT vid,ts,kind,detail FROM events ORDER BY id DESC LIMIT 60").fetchall()
        return {"visitors": n_visits,
                "visits": [dict(r) for r in visits],
                "events": [{"kind": r["kind"], "n": r["c"]} for r in ev],
                "daily": [dict(r) for r in daily],
                "recent": [dict(r) for r in recent]}

    # --------------------------------------------- 时间段日历 / 每日待办
    def get_blocks(self, owner: Optional[str] = None) -> List[Dict]:
        with self._lock:
            if owner is None:
                rows = self._conn.execute(
                    "SELECT id,weekday,start_hour,end_hour,label FROM schedule_blocks "
                    "ORDER BY weekday,start_hour").fetchall()
            else:
                rows = self._conn.execute(
                    "SELECT id,weekday,start_hour,end_hour,label FROM schedule_blocks "
                    "WHERE owner=? ORDER BY weekday,start_hour", (owner,)).fetchall()
        return [dict(r) for r in rows]

    def put_block(self, weekday: int, start_hour: int, end_hour: int, label: str = "",
                  owner: str = "") -> int:
        with self._lock:
            cur = self._conn.execute(
                "INSERT INTO schedule_blocks(weekday,start_hour,end_hour,label,created_at,owner) "
                "VALUES(?,?,?,?,?,?)",
                (int(weekday), int(start_hour), int(end_hour), label,
                 datetime.now().isoformat(timespec="seconds"), owner or ""))
            self._conn.commit()
            return int(cur.lastrowid)

    def del_block(self, bid: int, owner: Optional[str] = None) -> bool:
        with self._lock:
            if owner is None:
                cur = self._conn.execute("DELETE FROM schedule_blocks WHERE id=?", (int(bid),))
            else:
                cur = self._conn.execute(
                    "DELETE FROM schedule_blocks WHERE id=? AND owner=?", (int(bid), owner))
            self._conn.commit()
            return cur.rowcount > 0

    def get_todos(self, date: str = "", owner: Optional[str] = None) -> List[Dict]:
        with self._lock:
            sql = "SELECT id,date,text,done FROM todos WHERE 1=1"
            args: list = []
            if date:
                sql += " AND date=?"
                args.append(date)
            if owner is not None:
                sql += " AND owner=?"
                args.append(owner)
            sql += " ORDER BY date DESC, done, id"
            rows = self._conn.execute(sql, args).fetchall()
        return [dict(r) for r in rows]

    def put_todo(self, date: str, text: str, owner: str = "") -> int:
        with self._lock:
            cur = self._conn.execute(
                "INSERT INTO todos(date,text,done,created_at,owner) VALUES(?,?,0,?,?)",
                (date, text, datetime.now().isoformat(timespec="seconds"), owner or ""))
            self._conn.commit()
            return int(cur.lastrowid)

    def toggle_todo(self, tid: int, done: bool, owner: Optional[str] = None) -> bool:
        with self._lock:
            if owner is None:
                cur = self._conn.execute("UPDATE todos SET done=? WHERE id=?",
                                         (1 if done else 0, int(tid)))
            else:
                cur = self._conn.execute("UPDATE todos SET done=? WHERE id=? AND owner=?",
                                         (1 if done else 0, int(tid), owner))
            self._conn.commit()
            return cur.rowcount > 0

    def del_todo(self, tid: int, owner: Optional[str] = None) -> bool:
        with self._lock:
            if owner is None:
                cur = self._conn.execute("DELETE FROM todos WHERE id=?", (int(tid),))
            else:
                cur = self._conn.execute("DELETE FROM todos WHERE id=? AND owner=?",
                                         (int(tid), owner))
            self._conn.commit()
            return cur.rowcount > 0

    def contribution_stats(self) -> Dict:
        with self._lock:
            t = self._conn.execute("SELECT COUNT(*) c, SUM(adds) s FROM contributions").fetchone()
            v = self._conn.execute("SELECT COUNT(DISTINCT vid) c FROM contribution_visitors").fetchone()
        return {"sites": t["c"] or 0, "adds": t["s"] or 0, "visitors": v["c"] or 0}

    def my_contributions(self, vid: str) -> Dict:
        """个体视角只给自己的贡献数：我看得到「我加了几个站」，看不到热度榜。"""
        if not vid:
            return {"sites": 0, "adds": 0}
        with self._lock:
            r = self._conn.execute(
                "SELECT COUNT(*) c FROM contribution_visitors WHERE vid=?", (vid,)).fetchone()
        return {"sites": r["c"] or 0, "adds": r["c"] or 0, "self": True}

    def get_source(self, url: str) -> Optional[Source]:
        with self._lock:
            row = self._conn.execute("SELECT data FROM sources WHERE url=?", (url,)).fetchone()
        return Source.from_dict(json.loads(row["data"])) if row else None

    def count_sources(self, owner: Optional[str] = None) -> int:
        with self._lock:
            if owner is None:
                return self._conn.execute("SELECT COUNT(*) AS c FROM sources").fetchone()["c"]
            return self._conn.execute("SELECT COUNT(*) AS c FROM sources WHERE owner=?",
                                      (owner,)).fetchone()["c"]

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

    def sum_latest_intel(self) -> int:
        """看板用：所有人最近一轮结果里提炼到的情报总条数（不重复计同一人历史）。"""
        n = 0
        with self._lock:
            rows = self._conn.execute("SELECT v FROM kv WHERE k LIKE 'latest:%'").fetchall()
        for r in rows:
            try:
                n += len((json.loads(r["v"]) or {}).get("intel") or [])
            except (TypeError, ValueError):
                continue
        return n

    def get_kv(self, k: str, default=None):
        v = self._kv_get(k)
        return default if v is None else v

    def put_kv(self, k: str, v) -> None:
        self._kv_put(k, v)

    # ---------------------------------------------------------------- 站主看板
    def stats(self, days: int = 30) -> Dict:
        """看板用的实测聚合：全部来自 visits/events/todos/contributions，无估算。"""
        with self._lock:
            q = self._conn.execute
            visitors = q("SELECT COUNT(*) c FROM visits").fetchone()["c"]
            ev_total = q("SELECT COUNT(*) c FROM events").fetchone()["c"]
            by_kind = q("SELECT kind, COUNT(*) c FROM events GROUP BY kind ORDER BY c DESC").fetchall()
            daily = q("SELECT substr(ts,1,10) d, COUNT(DISTINCT vid) v, COUNT(*) e FROM events "
                      "GROUP BY d ORDER BY d ASC LIMIT ?", (days,)).fetchall()
            active7 = q("SELECT COUNT(DISTINCT vid) c FROM events WHERE ts >= ?",
                        ((datetime.now() - timedelta(days=7)).isoformat(timespec="seconds"),)).fetchone()["c"]
            recent = q("SELECT vid,ts,kind,detail FROM events ORDER BY id DESC LIMIT 80").fetchall()
            td = q("SELECT COUNT(*) c, COALESCE(SUM(done),0) d FROM todos").fetchone()
            blocks = q("SELECT COUNT(*) c FROM schedule_blocks").fetchone()["c"]
            srcs = q("SELECT COUNT(*) c FROM sources WHERE enabled=1").fetchone()["c"]
            ct = q("SELECT COUNT(*) c, COALESCE(SUM(adds),0) s FROM contributions").fetchone()
            cvis = q("SELECT COUNT(DISTINCT vid) c FROM contribution_visitors").fetchone()["c"]
            span = q("SELECT MIN(ts) a, MAX(ts) b FROM events").fetchone()
        ids = self.identity_stats()
        return {
            "visitors": visitors, "events_total": ev_total,
            "persons": ids["persons"], "devices": ids["devices"],
            "per_person": ids["per_person"], "merged": ids["merged"],
            "signed": ids["signed"], "legacy": ids["legacy"],
            "networks": ids["networks"], "tamper": ids["tamper"],
            "events": [{"kind": r["kind"], "n": r["c"]} for r in by_kind],
            "daily": [dict(r) for r in daily], "active_7d": active7,
            "recent": [dict(r) for r in recent],
            "todos": td["c"] or 0, "todos_done": td["d"] or 0,
            "blocks": blocks, "sources": srcs,
            "contrib_sites": ct["c"] or 0, "contrib_adds": ct["s"] or 0,
            "contrib_visitors": cvis or 0,
            "first_seen": span["a"] or "", "last_seen": span["b"] or "",
        }

    def tables(self, limit: int = 5000) -> Dict:
        """整份导出：审计与使用记录原样给出，便于外部复算与留档。"""
        with self._lock:
            q = self._conn.execute
            ev = q("SELECT id,vid,ts,kind,detail FROM events ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
            vs = q("SELECT vid,first_seen,last_seen,hits,ua,label FROM visits ORDER BY last_seen DESC LIMIT ?",
                   (limit,)).fetchall()
            td = q("SELECT id,date,text,done,created_at FROM todos ORDER BY date DESC, id DESC LIMIT ?",
                   (limit,)).fetchall()
            bl = q("SELECT id,weekday,start_hour,end_hour,label,created_at FROM schedule_blocks "
                   "ORDER BY weekday,start_hour").fetchall()
            co = q("SELECT url,host,category,adds,visitors,first_seen,last_seen FROM contributions "
                   "ORDER BY adds DESC LIMIT ?", (limit,)).fetchall()
            src = q("SELECT url,category,enabled FROM sources ORDER BY category,url").fetchall()
            ps = q("SELECT person,fp_hash,ip_hint,first_seen,last_seen,vids,hits FROM persons "
                   "ORDER BY last_seen DESC LIMIT ?", (limit,)).fetchall()
        return {"events": [dict(r) for r in ev], "visits": [dict(r) for r in vs],
                "persons": [dict(r) for r in ps],
                "todos": [dict(r) for r in td], "blocks": [dict(r) for r in bl],
                "contributions": [dict(r) for r in co], "sources": [dict(r) for r in src]}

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
    def owner_context(self, owner: str):
        """采集线程里标记「这次跑出来的审计记录属于谁」，审计页据此只给自己看。"""
        if not hasattr(self, "_ctx"):
            self._ctx = threading.local()
        self._ctx.owner = owner or ""

    def audit(self, record: dict) -> None:
        record["ts"] = datetime.now().isoformat(timespec="seconds")
        ctx = getattr(self, "_ctx", None)
        if ctx is not None and getattr(ctx, "owner", ""):
            record.setdefault("owner", ctx.owner)
        os.makedirs(os.path.dirname(self.audit_path) or ".", exist_ok=True)
        with open(self.audit_path, "a", encoding="utf-8") as f:
            f.write(json.dumps(record, ensure_ascii=False) + "\n")

    def read_audit(self, limit: int = 50, owner: Optional[str] = None) -> List[dict]:
        if not os.path.exists(self.audit_path):
            return []
        with open(self.audit_path, "r", encoding="utf-8") as f:
            lines = [l for l in f if l.strip()]
        out = [json.loads(l) for l in lines]
        if owner is not None:
            out = [r for r in out if (r.get("owner") or "") == owner]
        return out[-limit:]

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
