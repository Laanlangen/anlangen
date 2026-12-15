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

import hashlib
import json
import os
import secrets
import sqlite3
import sys
import threading
import time
from datetime import datetime, timedelta
from typing import Dict, List, Optional
from urllib.parse import urlparse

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

-- 小组：企业/课程里「一个人圈信源、全组看得到下达」的最小单元。
-- 只存工作协作产生的记录（下达、交付、已读、确认），不存聊天内容之外的任何东西。
CREATE TABLE IF NOT EXISTS groups (
    gid        TEXT PRIMARY KEY,
    name       TEXT,
    code       TEXT UNIQUE,
    owner      TEXT,
    created_at TEXT
);
CREATE TABLE IF NOT EXISTS group_members (
    gid       TEXT NOT NULL,
    person    TEXT NOT NULL,
    role      TEXT DEFAULT 'member',
    shown     TEXT,
    joined_at TEXT,
    last_seen TEXT,
    PRIMARY KEY (gid, person)
);
CREATE TABLE IF NOT EXISTS group_posts (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    gid         TEXT NOT NULL,
    ts          TEXT,
    sender      TEXT,
    sender_name TEXT,
    kind        TEXT DEFAULT 'note',
    title       TEXT,
    body        TEXT,
    link        TEXT,
    due         TEXT,
    ref         TEXT
);
CREATE INDEX IF NOT EXISTS idx_group_posts_gid ON group_posts(gid, id);
CREATE TABLE IF NOT EXISTS group_reads (
    post_id INTEGER NOT NULL,
    person  TEXT NOT NULL,
    read_at TEXT,
    ack_at  TEXT,
    PRIMARY KEY (post_id, person)
);

-- 责任链上「手工推进」的那一步：真实流程里有机器看不出来的环节
-- （勘察、会签、采购、自检…）。这些环没有对应的系统动作，
-- 只能由人点一下「这一环过了」，并把人和时间记下来——否则流程一复杂，
-- 台账就只能装作只有五环。
CREATE TABLE IF NOT EXISTS chain_steps (
    id      INTEGER PRIMARY KEY AUTOINCREMENT,
    post_id INTEGER NOT NULL,
    stage   TEXT NOT NULL,
    person  TEXT NOT NULL,
    who     TEXT,
    at      TEXT NOT NULL,
    note    TEXT
);
CREATE INDEX IF NOT EXISTS idx_chain_steps_post ON chain_steps(post_id);

-- 网站库的「自定义分组」：只影响挑选与视图，不影响采集范围
CREATE TABLE IF NOT EXISTS site_groups (
    owner      TEXT NOT NULL,
    name       TEXT NOT NULL,
    created_at TEXT,
    PRIMARY KEY (owner, name)
);
CREATE TABLE IF NOT EXISTS site_group_items (
    owner TEXT NOT NULL,
    name  TEXT NOT NULL,
    url   TEXT NOT NULL,
    PRIMARY KEY (owner, name, url)
);

-- 企业令牌：站主的身份就是令牌的身份。
-- 一张令牌 = 一个可追到人的凭据：谁发的、给谁用、什么时候用过几次、现在还能不能用。
-- 明文只在生成时回一次，库里只留 sha256 与前 6 位（人工核对用），
-- 这样「数据库被拿走」不等于「令牌被拿走」。
CREATE TABLE IF NOT EXISTS enterprise_tokens (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    tid        TEXT UNIQUE NOT NULL,
    label      TEXT,
    org        TEXT,
    role       TEXT DEFAULT 'operator',
    hash       TEXT NOT NULL,
    prefix     TEXT,
    created_at TEXT,
    created_by TEXT,
    last_used  TEXT,
    uses       INTEGER DEFAULT 0,
    status     TEXT DEFAULT 'active',
    revoked_at TEXT,
    revoked_by TEXT,
    note       TEXT
);
CREATE INDEX IF NOT EXISTS idx_tokens_hash ON enterprise_tokens(hash);

-- 备案台账：只追加，不修改。每行带 prev/hash，构成哈希链——
-- 少一行、改一行、换一行，链都会断，verify 会指出断在第几条。
-- 「有法律效力」不是靠一句承诺，是靠：记录不可静默篡改 + 可离线独立校验 + 可导出存档。
CREATE TABLE IF NOT EXISTS token_ledger (
    id     INTEGER PRIMARY KEY AUTOINCREMENT,
    at     TEXT NOT NULL,
    tid    TEXT,
    action TEXT NOT NULL,
    actor  TEXT,
    ip     TEXT,
    path   TEXT,
    ua     TEXT,
    detail TEXT,
    prev   TEXT,
    hash   TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_ledger_tid ON token_ledger(tid, id);

-- 文档库：采集链的下游。解析/翻译/质检由独立插件项目做（LQA 方向），
-- 这里只定义「接口」与落库口径——插件把已经归一化的文档推进来，
-- 本项目负责去重、分级、留痕。两个项目靠这份契约联动，不靠代码耦合。
CREATE TABLE IF NOT EXISTS library_docs (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    fp          TEXT UNIQUE NOT NULL,
    title       TEXT,
    text        TEXT,
    url         TEXT,
    source      TEXT,
    lang        TEXT,
    level       TEXT DEFAULT 'private',
    tags        TEXT,
    published_at TEXT,
    plugin      TEXT,
    plugin_ver  TEXT,
    imported_at TEXT,
    updated_at  TEXT,
    words       INTEGER DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_docs_imported ON library_docs(imported_at);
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
        self._conn = self._open_db()
        self._migrate_legacy_json()
        self._ensure_identity_columns()

    def _open_db(self) -> sqlite3.Connection:
        """打开库；库坏了就隔离重建，绝不让整个服务起不来。

        为什么会坏：托管环境会在写盘中途把实例挂起/回收，SQLite 文件或 WAL
        可能停在半截。以前这里直接抛 DatabaseError，后果是**整站 502**——
        一个坏文件把工作台、企业台、站主台一起带走，而且用户无从下手。
        现在把坏文件改名留档（.corrupt-时间戳），另起一个空库，
        并在 stderr 明说「原文件在哪、可以拿来抢救」，不静默丢数据。
        """
        try:
            conn = sqlite3.connect(self.db_path, check_same_thread=False)
            conn.row_factory = sqlite3.Row
            with self._lock:
                conn.executescript(SCHEMA)
                try:
                    conn.execute("PRAGMA journal_mode=WAL")
                except sqlite3.DatabaseError:
                    pass
                conn.commit()
            # 上面 executerscript 只建表，读一次才真正把损坏的文件暴露出来
            conn.execute("SELECT COUNT(*) FROM kv").fetchone()
            return conn
        except sqlite3.DatabaseError as e:
            try:
                conn.close()
            except Exception:
                pass
            stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
            keep = "%s.corrupt-%s" % (self.db_path, stamp)
            try:
                os.replace(self.db_path, keep)
                for ext in ("-wal", "-shm"):
                    if os.path.exists(self.db_path + ext):
                        os.replace(self.db_path + ext, keep + ext)
            except OSError:
                keep = "（改名失败，已就地重建）"
            sys.stderr.write(
                "[store] 数据库损坏（%s），已隔离重建：%s\n"
                "[store] 原文件留在 %s，需要抢救数据时用它\n" % (e, self.db_path, keep))
            sys.stderr.flush()
            conn = sqlite3.connect(self.db_path, check_same_thread=False)
            conn.row_factory = sqlite3.Row
            with self._lock:
                conn.executescript(SCHEMA)
                conn.commit()
            return conn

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
        self._ensure_group_columns()

    def _ensure_group_columns(self) -> None:
        """小组是后加的：老库要补列，不能让人重建库。"""
        want = {"groups": {"project": "TEXT", "share_pool": "INTEGER DEFAULT 0"},
                # progress_at：进度是什么时候改的。原来只有 read_at（第一次打开），
                # 拿它当交付时间会把人「打开」的时间算成「交付」的时间，责任链就是假的
                "group_reads": {"progress": "INTEGER DEFAULT 0", "progress_at": "TEXT"}}
        with self._lock:
            for table, cols in want.items():
                have = {r["name"] for r in self._conn.execute(
                    f"PRAGMA table_info({table})").fetchall()}
                for col, typ in cols.items():
                    if col not in have:
                        self._conn.execute(f"ALTER TABLE {table} ADD COLUMN {col} {typ}")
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
    def get_sources(self, owner: Optional[str] = None,
                    include_shared: bool = False) -> List[Source]:
        """owner=None：全部（站主视角/导出）；传人：只看这个人的信源。

        include_shared=True：再并上「我所在、且开了共享的组」里组长圈定的站（只读）。
        一个人的重复劳动就是这么省掉的——组长圈一次，全组可采。
        """
        with self._lock:
            if owner is None:
                rows = self._conn.execute("SELECT data FROM sources ORDER BY rowid").fetchall()
            else:
                rows = self._conn.execute(
                    "SELECT data FROM sources WHERE owner=? ORDER BY rowid", (owner,)).fetchall()
                if include_shared and owner:
                    rows = list(rows) + self._conn.execute(
                        "SELECT s.data FROM sources s WHERE s.owner IN ("
                        " SELECT l.person FROM group_members me"
                        " JOIN groups g ON g.gid=me.gid AND COALESCE(g.share_pool,0)=1"
                        " JOIN group_members l ON l.gid=g.gid AND l.role='lead'"
                        " WHERE me.person=? AND l.person<>?)"
                        " AND s.owner<>? ORDER BY s.rowid",
                        (owner, owner, owner)).fetchall()
        out, seen = [], set()
        for r in rows:
            s = Source.from_dict(json.loads(r["data"]))
            if owner is None:          # 全站视角：原样返回，不做去重（导出要看到每个人各一份）
                out.append(s)
                continue
            key = (s.url or "").rstrip("/").lower()
            if key in seen:            # 个人视角：共享池与自己的重叠时只留一份
                continue
            seen.add(key)
            out.append(s)
        return out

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
                (vid, datetime.now().isoformat(timespec="seconds"), kind[:40], str(detail)[:200]))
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

    # ---------------------------------------------------------------- 小组 / 下达
    # 为什么要这块：聊天工具解决「说过了」，但不解决「谁真的看了、谁交了东西」。
    # 这里只记三件事——下达发出去、有人读过、有人确认/交付。别的一概不存。
    @staticmethod
    def _group_code() -> str:
        import secrets as _s
        return _s.token_urlsafe(6)[:7].upper().replace("-", "X").replace("_", "Y")

    def group_create(self, name: str, owner: str, shown: str = "") -> Dict:
        import secrets as _s
        gid = "g" + _s.token_urlsafe(6).replace("-", "").replace("_", "")[:10]
        code = self._group_code()
        now = datetime.now().isoformat(timespec="seconds")
        with self._lock:
            for _ in range(6):
                try:
                    self._conn.execute(
                        "INSERT INTO groups(gid,name,code,owner,created_at) VALUES(?,?,?,?,?)",
                        (gid, (name or "未命名小组")[:40], code, owner, now))
                    break
                except sqlite3.IntegrityError:
                    code = self._group_code()
            self._conn.execute(
                "INSERT OR REPLACE INTO group_members(gid,person,role,shown,joined_at,last_seen)"
                " VALUES(?,?,?,?,?,?)", (gid, owner, "lead", (shown or "")[:24], now, now))
            self._conn.commit()
        return {"gid": gid, "code": code, "name": name}

    def group_join(self, code: str, person: str, shown: str = "") -> Dict:
        code = (code or "").strip().upper()
        now = datetime.now().isoformat(timespec="seconds")
        with self._lock:
            g = self._conn.execute("SELECT * FROM groups WHERE code=?", (code,)).fetchone()
            if not g:
                return {"ok": False, "error": "邀请码不对，或这个小组已经解散"}
            self._conn.execute(
                "INSERT INTO group_members(gid,person,role,shown,joined_at,last_seen)"
                " VALUES(?,?,?,?,?,?) ON CONFLICT(gid,person) DO UPDATE SET"
                " shown=COALESCE(NULLIF(excluded.shown,''),group_members.shown), last_seen=?",
                (g["gid"], person, "member", (shown or "")[:24], now, now, now))
            self._conn.commit()
        return {"ok": True, "gid": g["gid"], "name": g["name"]}

    def group_of(self, person: str) -> Dict:
        """这个人所在的小组（一人先只归一个组）+ 成员 + 下达 + 我的已读状态。"""
        with self._lock:
            row = self._conn.execute(
                "SELECT g.* FROM groups g JOIN group_members m ON m.gid=g.gid"
                " WHERE m.person=? ORDER BY m.joined_at LIMIT 1", (person,)).fetchone()
            if not row:
                return {"in_group": False}
            self._conn.execute("UPDATE group_members SET last_seen=? WHERE gid=? AND person=?",
                               (datetime.now().isoformat(timespec="seconds"),
                                row["gid"], person))
            self._conn.commit()
            gid = row["gid"]
            members = [dict(r) for r in self._conn.execute(
                "SELECT person,role,shown,joined_at,last_seen FROM group_members"
                " WHERE gid=? ORDER BY CASE role WHEN 'lead' THEN 0 ELSE 1 END, joined_at",
                (gid,)).fetchall()]
            posts = [dict(r) for r in self._conn.execute(
                "SELECT * FROM group_posts WHERE gid=? ORDER BY id DESC LIMIT 120",
                (gid,)).fetchall()]
            reads = {r["post_id"]: dict(r) for r in self._conn.execute(
                "SELECT * FROM group_reads WHERE person=? AND post_id IN"
                " (SELECT id FROM group_posts WHERE gid=?)", (person, gid)).fetchall()}
            stat = {}
            # 回执只算「别人」：发起人自己那一格不算已读，否则 1/2 会被读成有组员看过
            agg = self._conn.execute(
                "SELECT r.post_id AS pid, COUNT(*) AS n,"
                " SUM(CASE WHEN r.ack_at IS NOT NULL THEN 1 ELSE 0 END) AS a,"
                " COALESCE(AVG(CASE WHEN r.progress>0 THEN r.progress END),0) AS pg"
                " FROM group_reads r JOIN group_posts p ON p.id=r.post_id"
                " WHERE p.gid=? AND r.person<>p.sender GROUP BY r.post_id",
                (gid,)).fetchall()
            for r in agg:
                stat[r["pid"]] = {"read": r["n"], "ack": r["a"] or 0,
                                  "prog": round(r["pg"] or 0)}
            # 每一条下达 × 每个组员的状态：组长要能一眼看出谁卡在 50%
            per = self._conn.execute(
                "SELECT r.post_id AS pid, r.person AS person, r.progress AS pg,"
                " r.ack_at AS ack, r.read_at AS rd FROM group_reads r"
                " JOIN group_posts p ON p.id=r.post_id WHERE p.gid=?",
                (gid,)).fetchall()
            for x in per:
                stat.setdefault(x["pid"], {"read": 0, "ack": 0, "prog": 0}) \
                    .setdefault("peers", []).append(
                        {"person": x["person"], "progress": x["pg"] or 0,
                         "ack": bool(x["ack"]), "read": bool(x["rd"])})
        role = next((m["role"] for m in members if m["person"] == person), "member")
        for p in posts:
            p["mine"] = reads.get(p["id"], {})
            p["read_n"] = stat.get(p["id"], {}).get("read", 0)
            p["ack_n"] = stat.get(p["id"], {}).get("ack", 0)
            p["progress"] = stat.get(p["id"], {}).get("prog", 0)
            p["peers"] = [x for x in stat.get(p["id"], {}).get("peers", [])
                          if x["person"] != p.get("sender")]
            p["is_mine"] = p.get("sender") == person
        return {"in_group": True, "gid": gid, "name": row["name"], "code": row["code"],
                "project": row["project"] if "project" in row.keys() else "",
                "share_pool": bool(row["share_pool"]) if "share_pool" in row.keys() else False,
                "owner": row["owner"], "role": role, "members": members, "posts": posts,
                "unread": sum(1 for p in posts
                              if not p["is_mine"] and not p["mine"].get("read_at")),
                "need_ack": sum(1 for p in posts
                                if p.get("kind") in ("task", "doc") and not p["is_mine"]
                                and not p["mine"].get("ack_at"))}

    def group_post(self, gid: str, sender: str, sender_name: str = "", kind: str = "note",
                   title: str = "", body: str = "", link: str = "", due: str = "",
                   ref: str = "") -> Dict:
        kind = kind if kind in ("task", "doc", "note", "digest") else "note"
        now = datetime.now().isoformat(timespec="seconds")
        with self._lock:
            ok = self._conn.execute("SELECT 1 FROM group_members WHERE gid=? AND person=?",
                                    (gid, sender)).fetchone()
            if not ok:
                return {"ok": False, "error": "你不在这个小组里"}
            cur = self._conn.execute(
                "INSERT INTO group_posts(gid,ts,sender,sender_name,kind,title,body,link,due,ref)"
                " VALUES(?,?,?,?,?,?,?,?,?,?)",
                (gid, now, sender, (sender_name or "")[:24], kind, (title or "")[:120],
                 (body or "")[:4000], (link or "")[:400], (due or "")[:32], (ref or "")[:60]))
            pid = cur.lastrowid
            # 发起人自己算已读（不然回执表里永远缺一格）
            self._conn.execute(
                "INSERT OR REPLACE INTO group_reads(post_id,person,read_at) VALUES(?,?,?)",
                (pid, sender, now))
            self._conn.commit()
        return {"ok": True, "id": pid}

    def group_mark(self, post_id: int, person: str, ack: bool = False) -> Dict:
        now = datetime.now().isoformat(timespec="seconds")
        with self._lock:
            row = self._conn.execute("SELECT gid FROM group_posts WHERE id=?",
                                     (post_id,)).fetchone()
            if not row:
                return {"ok": False, "error": "这条下达不存在"}
            mem = self._conn.execute("SELECT 1 FROM group_members WHERE gid=? AND person=?",
                                     (row["gid"], person)).fetchone()
            if not mem:
                return {"ok": False, "error": "你不在这个小组里"}
            if ack:
                self._conn.execute(
                    "INSERT INTO group_reads(post_id,person,read_at,ack_at) VALUES(?,?,?,?)"
                    " ON CONFLICT(post_id,person) DO UPDATE SET"
                    " read_at=COALESCE(group_reads.read_at,excluded.read_at), ack_at=excluded.ack_at",
                    (post_id, person, now, now))
            else:
                self._conn.execute(
                    "INSERT OR IGNORE INTO group_reads(post_id,person,read_at) VALUES(?,?,?)",
                    (post_id, person, now))
            self._conn.commit()
        return {"ok": True}

    def group_progress(self, post_id: int, person: str, pct: int) -> Dict:
        """把「这一步做到几成」记成百分比：0/25/50/75/100。"""
        pct = max(0, min(100, int(pct)))
        now = datetime.now().isoformat(timespec="seconds")
        with self._lock:
            row = self._conn.execute("SELECT gid FROM group_posts WHERE id=?",
                                     (post_id,)).fetchone()
            if not row:
                return {"ok": False, "error": "这条下达不存在"}
            mem = self._conn.execute("SELECT 1 FROM group_members WHERE gid=? AND person=?",
                                     (row["gid"], person)).fetchone()
            if not mem:
                return {"ok": False, "error": "你不在这个小组里"}
            self._conn.execute(
                "INSERT INTO group_reads(post_id,person,read_at,progress,progress_at)"
                " VALUES(?,?,?,?,?)"
                " ON CONFLICT(post_id,person) DO UPDATE SET"
                " read_at=COALESCE(group_reads.read_at,excluded.read_at),"
                " progress=excluded.progress, progress_at=excluded.progress_at",
                (post_id, person, now, pct, now))
            self._conn.commit()
        return {"ok": True, "progress": pct}

    def group_share_pool(self, gid: str, person: str, on: bool) -> Dict:
        """组长把「我圈的信源」对全组开放，成员只读可采、不能改。"""
        with self._lock:
            lead = self._conn.execute(
                "SELECT 1 FROM group_members WHERE gid=? AND person=? AND role='lead'",
                (gid, person)).fetchone()
            if not lead:
                return {"ok": False, "error": "只有组长能开共享池"}
            self._conn.execute("UPDATE groups SET share_pool=? WHERE gid=?",
                               (1 if on else 0, gid))
            self._conn.commit()
        return {"ok": True, "share_pool": bool(on)}

    def group_dispatch(self, owner: str, shown: str, project: str, title: str,
                       body: str = "", due: str = "", kind: str = "task") -> Dict:
        """下发即建组：不用先建群、也不用把邀请码一个个发出去。

        同一个项目名复用同一个组（后续跟进都落在同一条链上），返回一条「点开就进组」的链接。
        """
        project = (project or title or "未命名项目").strip()[:40]
        now = datetime.now().isoformat(timespec="seconds")
        with self._lock:
            row = self._conn.execute(
                "SELECT gid,code FROM groups WHERE owner=? AND COALESCE(project,'')=?",
                (owner, project)).fetchone()
        if row:
            gid, code = row["gid"], row["code"]
            # 组长自己保证在组里（老组可能建了没写）
            with self._lock:
                self._conn.execute(
                    "INSERT OR IGNORE INTO group_members(gid,person,role,shown,joined_at,last_seen)"
                    " VALUES(?,?,?,?,?,?)", (gid, owner, "lead", shown[:24], now, now))
                self._conn.commit()
        else:
            got = self.group_create(project, owner, shown)
            gid, code = got["gid"], got["code"]
            with self._lock:
                self._conn.execute("UPDATE groups SET project=? WHERE gid=?", (project, gid))
                self._conn.commit()
        post = self.group_post(gid, owner, shown, kind, title, body, "", due, project)
        return {"ok": bool(post.get("ok")), "gid": gid, "code": code,
                "project": project, "id": post.get("id"),
                "link": "/?g=" + code}

    # ---------------------------------------------------------------- 网站库分组
    def site_groups(self, owner: str) -> List[Dict]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT g.name AS name, COUNT(i.url) AS n FROM site_groups g"
                " LEFT JOIN site_group_items i ON i.owner=g.owner AND i.name=g.name"
                " WHERE g.owner=? GROUP BY g.name ORDER BY g.created_at", (owner,)).fetchall()
            items = self._conn.execute(
                "SELECT name,url FROM site_group_items WHERE owner=? ORDER BY rowid",
                (owner,)).fetchall()
        by = {}
        for it in items:
            by.setdefault(it["name"], []).append(it["url"])
        return [{"name": r["name"], "count": r["n"], "urls": by.get(r["name"], [])}
                for r in rows]

    def site_group_op(self, op: str, owner: str, name: str,
                      urls: Optional[List[str]] = None, newname: str = "") -> Dict:
        name = (name or "").strip()[:24]
        urls = [u for u in (urls or []) if u]
        now = datetime.now().isoformat(timespec="seconds")
        with self._lock:
            if op == "create":
                if not name:
                    return {"ok": False, "error": "分组名不能空"}
                self._conn.execute(
                    "INSERT OR IGNORE INTO site_groups(owner,name,created_at) VALUES(?,?,?)",
                    (owner, name, now))
            elif op == "rename":
                newname = (newname or "").strip()[:24]
                if not name or not newname:
                    return {"ok": False, "error": "名字不能空"}
                self._conn.execute("UPDATE site_groups SET name=? WHERE owner=? AND name=?",
                                   (newname, owner, name))
                self._conn.execute("UPDATE site_group_items SET name=? WHERE owner=? AND name=?",
                                   (newname, owner, name))
            elif op == "delete":
                self._conn.execute("DELETE FROM site_group_items WHERE owner=? AND name=?",
                                   (owner, name))
                self._conn.execute("DELETE FROM site_groups WHERE owner=? AND name=?",
                                   (owner, name))
            elif op in ("add", "remove"):
                if not name:
                    return {"ok": False, "error": "先选分组"}
                self._conn.execute(
                    "INSERT OR IGNORE INTO site_groups(owner,name,created_at) VALUES(?,?,?)",
                    (owner, name, now))
                if op == "add":
                    self._conn.executemany(
                        "INSERT OR IGNORE INTO site_group_items(owner,name,url) VALUES(?,?,?)",
                        [(owner, name, u) for u in urls])
                else:
                    self._conn.executemany(
                        "DELETE FROM site_group_items WHERE owner=? AND name=? AND url=?",
                        [(owner, name, u) for u in urls])
            else:
                return {"ok": False, "error": "未知操作"}
            self._conn.commit()
        return {"ok": True, "groups": self.site_groups(owner)}

    def group_code(self, gid: str) -> str:
        with self._lock:
            r = self._conn.execute("SELECT code FROM groups WHERE gid=?", (gid,)).fetchone()
        return r["code"] if r else ""

    def group_console(self, days: int = 7) -> Dict:
        """管理者监控：谁在用、谁在产、谁没读、谁没交。只出工作侧的计数。"""
        since = (datetime.now() - timedelta(days=days)).isoformat(timespec="seconds")
        with self._lock:
            gs = [dict(r) for r in self._conn.execute(
                "SELECT gid,name,code,project,share_pool,created_at FROM groups"
                " ORDER BY created_at DESC").fetchall()]
            members = [dict(r) for r in self._conn.execute(
                "SELECT gid,person,role,shown,joined_at,last_seen FROM group_members").fetchall()]
            posts = [dict(r) for r in self._conn.execute(
                "SELECT id,gid,ts,sender,kind,title,due FROM group_posts"
                " ORDER BY id DESC LIMIT 300").fetchall()]
            reads = [dict(r) for r in self._conn.execute(
                "SELECT post_id,person,read_at,ack_at,progress FROM group_reads").fetchall()]
            # 每人的采集/产出：只统计 7 天内的真实事件（events 按设备号记，靠 visits 归到人）
            ev = {}
            for r in self._conn.execute(
                    "SELECT v.person AS person, e.kind AS kind, COUNT(*) AS n FROM events e"
                    " JOIN visits v ON v.vid=e.vid"
                    " WHERE e.ts>=? GROUP BY v.person, e.kind", (since,)).fetchall():
                ev.setdefault(r["person"], {})[r["kind"]] = r["n"]
        per_person = {}
        for m in members:
            per_person.setdefault(m["person"], []).append(m)

        def intel_of(p: str) -> int:
            v = self.get_kv("latest:" + p) or {}
            return len(v.get("intel") or [])

        # 回执率：每条任务/文档 × 除发起人外的组员，实际确认的比例
        expected = 0
        for p in posts:
            if p["kind"] in ("task", "doc"):
                expected += max(0, len([m for m in members if m["gid"] == p["gid"]]) - 1)
        got_ack = len([r for r in reads if r.get("ack_at")])
        rows = []
        for person, ms in per_person.items():
            kind = ev.get(person, {})
            mine_reads = [r for r in reads if r["person"] == person]
            my_gids = {m["gid"] for m in ms}
            todo_posts = [p for p in posts
                          if p["kind"] in ("task", "doc") and p["gid"] in my_gids]
            unread = 0
            for p in todo_posts:
                if p["sender"] == person:
                    continue
                hit = next((r for r in mine_reads if r["post_id"] == p["id"]), None)
                if not hit or not hit.get("read_at"):
                    unread += 1
            acked = len([r for r in mine_reads if r.get("ack_at")])
            # 我手上这些活做到几成（只算别人派给我的）
            my_tasks = [p for p in posts
                        if p["kind"] in ("task", "doc") and p["sender"] != person
                        and any(m["gid"] == p["gid"] for m in ms)]
            prs = []
            for p in my_tasks:
                hit = next((r for r in mine_reads if r["post_id"] == p["id"]), None)
                prs.append((hit or {}).get("progress") or 0)
            prog = round(sum(prs) / len(prs)) if prs else 0
            rows.append({
                "person": person,
                "shown": ms[0].get("shown") or person[:8],
                "role": ms[0].get("role") or "member",
                "group": next((g["name"] for g in gs if g["gid"] == ms[0]["gid"]), ""),
                "gid": ms[0]["gid"],
                "joined": ms[0].get("joined_at", ""),
                "last_seen": max([m.get("last_seen") or "" for m in ms] or [""]),
                "runs": kind.get("run_start", 0),
                "sources": kind.get("add_source", 0) + kind.get("import_sites", 0),
                "intel": intel_of(person),
                # 协作动作直接数表，不依赖事件是否记全
                "posts": len([p for p in posts if p["sender"] == person]),
                "delivers": len([p for p in posts
                                 if p["sender"] == person and p["kind"] == "digest"]),
                "unread": unread,
                "acks": acked,
                "progress": prog,
                "tasks": len(my_tasks),
            })
        rows.sort(key=lambda r: (r["unread"] == 0, r["last_seen"]), reverse=True)
        matrix = []
        for p in posts[:40]:
            rlist = [r for r in reads
                     if r["post_id"] == p["id"] and r["person"] != p["sender"]]
            matrix.append({
                **p,
                "read": [r["person"] for r in rlist if r.get("read_at")],
                "ack": [r["person"] for r in rlist if r.get("ack_at")],
                "total": len([m for m in members if m["gid"] == p["gid"]]),
                "progress": (round(sum([r.get("progress") or 0 for r in rlist]) /
                                   max(1, len(rlist))) if rlist else 0),
                "members": [{"person": m["person"], "shown": m.get("shown") or m["person"][:8],
                             "read": bool(next((x for x in rlist if x["person"] == m["person"]
                                                and x.get("read_at")), None)),
                             "ack": bool(next((x for x in rlist if x["person"] == m["person"]
                                               and x.get("ack_at")), None)),
                             "progress": next((x.get("progress") or 0 for x in rlist
                                               if x["person"] == m["person"]), 0)}
                            for m in members if m["gid"] == p["gid"] and m["person"] != p["sender"]],
            })
        # 项目树：项目 → 分支（每条下达 → 成员状态）。管理者的跟进视角就长这样
        projects = []
        for g in gs:
            gp = [p for p in matrix if p["gid"] == g["gid"]]
            gm = [m for m in members if m["gid"] == g["gid"]]
            gp_task = [p for p in gp if p["kind"] in ("task", "doc")]
            prog = (round(sum([p.get("progress") or 0 for p in gp_task]) / len(gp_task))
                    if gp_task else 0)
            exp = sum(max(0, len(gm) - 1) for p in gp if p["kind"] in ("task", "doc"))
            ok = sum(len(p["ack"]) for p in gp if p["kind"] in ("task", "doc"))
            projects.append({
                "gid": g["gid"], "project": g.get("project") or g["name"],
                "name": g["name"], "code": g["code"], "share_pool": bool(g.get("share_pool")),
                "members": [{"person": m["person"], "shown": m.get("shown") or m["person"][:8],
                             "role": m["role"]} for m in gm],
                "tasks": [{"id": p["id"], "title": p["title"], "kind": p["kind"],
                           "due": p["due"], "progress": p.get("progress") or 0,
                           "read": len(p["read"]), "ack": len(p["ack"]),
                           "total": max(0, p["total"] - 1),
                           "members": p.get("members") or []} for p in gp],
                "progress": prog,
                "ack_rate": round(100.0 * ok / exp, 1) if exp else 0.0,
            })
        return {"groups": gs, "members": rows, "posts": matrix, "projects": projects,
                "window_days": days,
                "stats": {
                    "people": len(rows),
                    "active_today": len([r for r in rows
                                         if (r["last_seen"] or "")[:10] ==
                                         datetime.now().date().isoformat()]),
                    "unread": sum(r["unread"] for r in rows),
                    "tasks": len([p for p in posts if p["kind"] in ("task", "doc")]),
                    "ack_rate": round(100.0 * got_ack / expected, 1) if expected else 0.0,
                    "silent": len([r for r in rows
                                   if not r["runs"] and not r["posts"] and not r["intel"]]),
                }}

    # ---------------------------------------------------------------- 企业版数据台
    def _ent_counts(self, since: str, until: Optional[str] = None) -> Dict:
        """一个窗口内的六个原始计数。对比两个窗口时只换上下界，口径不动。"""
        hi = until or "9999-12-31T23:59:59"
        with self._lock:
            def n(sql: str) -> int:
                r = self._conn.execute(sql, (since, hi)).fetchone()
                return (r["n"] if r else 0) or 0
            return {
                "runs": n("SELECT COUNT(*) n FROM events e JOIN visits v ON v.vid=e.vid"
                          " WHERE e.kind IN ('run_start','run') AND v.person<>'anon'"
                          " AND e.ts>=? AND e.ts<?"),
                "dispatch": n("SELECT COUNT(*) n FROM group_posts"
                              " WHERE kind IN ('task','doc') AND ts>=? AND ts<?"),
                "read": n("SELECT COUNT(*) n FROM group_reads WHERE read_at IS NOT NULL"
                          " AND read_at>=? AND read_at<?"),
                "ack": n("SELECT COUNT(*) n FROM group_reads WHERE ack_at IS NOT NULL"
                         " AND ack_at>=? AND ack_at<?"),
                "digest": n("SELECT COUNT(*) n FROM group_posts WHERE kind='digest'"
                            " AND ts>=? AND ts<?"),
                "active": n("SELECT COUNT(DISTINCT v.person) n FROM events e"
                            " JOIN visits v ON v.vid=e.vid WHERE v.person<>'anon'"
                            " AND e.ts>=? AND e.ts<?"),
            }

    # 动作 → (中文, 样式, 大类)。大类只用来筛，不用来算分
    _TRACE = {
        "task": ("下达", "task", "dispatch"), "doc": ("下达", "task", "dispatch"),
        "dispatch": ("下发", "task", "dispatch"),
        "digest": ("交付", "ok", "deliver"), "deliver": ("交付提炼", "ok", "deliver"),
        "read": ("已读", "", "read"), "ack": ("确认", "ok", "ack"),
        "run_start": ("采集", "ok", "collect"), "run": ("采集", "ok", "collect"),
        "add_source": ("加信源", "", "collect"), "import_sites": ("导入信源", "", "collect"),
        "note": ("留言", "", "other"), "progress": ("改进度", "", "other"),
        "group_join": ("加入组", "", "other"), "group_create": ("建组", "", "other"),
    }
    _TRACE_GROUPS = (("dispatch", "下达"), ("read", "已读"), ("ack", "确认"),
                     ("deliver", "交付"), ("collect", "采集"), ("other", "其他"))

    def enterprise_trace(self, days: int = 7, who: str = "", group: str = "",
                         limit: int = 300) -> Dict:
        """动作流水：把 group_posts / group_reads / events 三张表摊成同一种行。

        - 每行都带 project：下达/交付取小组的项目名，采集取任务名，连不上就留空。
        - who 按 pid 精确筛（显示名可能重名，例如两个「李工」）。
        - 人计数与动作计数始终是本窗口全量，不随筛选缩水——否则「筛完只剩 2 条」
          会被误读成数据丢了。
        """
        days = max(1, min(90, 7 if days is None else int(days)))
        limit = max(20, min(600, 300 if limit is None else int(limit)))
        since = (datetime.now() - timedelta(days=days)).isoformat(timespec="seconds")
        with self._lock:
            posts = [dict(r) for r in self._conn.execute(
                "SELECT p.ts AS ts, p.sender AS pid,"
                " COALESCE(NULLIF(p.sender_name,''), m.shown, p.sender, '') AS who,"
                " p.kind AS kind, p.title AS title, p.due AS due, '' AS note,"
                " NULL AS progress, COALESCE(g.project, g.name, '') AS project"
                " FROM group_posts p LEFT JOIN groups g ON g.gid=p.gid"
                " LEFT JOIN group_members m ON m.person=p.sender AND m.gid=p.gid"
                " WHERE p.ts>=? ORDER BY p.ts DESC LIMIT 600", (since,)).fetchall()]
            reads = [dict(r) for r in self._conn.execute(
                "SELECT COALESCE(r.ack_at, r.read_at) AS ts, r.person AS pid,"
                " COALESCE(NULLIF(m.shown,''), r.person) AS who,"
                " CASE WHEN r.ack_at IS NOT NULL THEN 'ack' ELSE 'read' END AS kind,"
                " p.title AS title, '' AS note, r.progress AS progress,"
                " '' AS due, COALESCE(g.project, g.name, '') AS project"
                " FROM group_reads r JOIN group_posts p ON p.id=r.post_id"
                " LEFT JOIN groups g ON g.gid=p.gid"
                " LEFT JOIN group_members m ON m.person=r.person AND m.gid=p.gid"
                " WHERE COALESCE(r.ack_at, r.read_at)>=? AND r.person<>p.sender"
                " ORDER BY ts DESC LIMIT 600", (since,)).fetchall()]
            events = [dict(r) for r in self._conn.execute(
                "SELECT e.ts AS ts, v.person AS pid,"
                " COALESCE(NULLIF(v.label,''), v.person) AS who,"
                " e.kind AS kind, CAST(e.detail AS TEXT) AS note,"
                " '' AS title, '' AS due, NULL AS progress, '' AS project"
                " FROM events e JOIN visits v ON v.vid=e.vid"
                " WHERE e.ts>=? AND v.person<>'anon'"
                " AND e.kind IN ('run_start','run','add_source','import_sites')"
                " ORDER BY e.ts DESC LIMIT 600", (since,)).fetchall()]

        rows = []
        for r in posts + reads + events:
            kind = r.get("kind") or ""
            label, cls, grp = self._TRACE.get(kind, (kind, "", "other"))
            project = r.get("project") or ""
            title = r.get("title") or ""
            note = (r.get("note") or "").strip()
            if kind in ("run_start", "run") and note:
                # detail = "任务名|7d"：任务名就是这次采集的项目名，跨度放备注
                parts = note.split("|", 1)
                project = project or parts[0].strip()
                note = parts[1].strip() if len(parts) > 1 else ""
            if kind in ("add_source", "import_sites") and note:
                # 加信源没有项目，但「对象」那一列要能看出加的是哪个站
                try:
                    title = urlparse(note).netloc.replace("www.", "") or note[:60]
                except ValueError:
                    title = note[:60]
                note = ""
            rows.append({"ts": r.get("ts") or "", "pid": r.get("pid") or "",
                         "who": r.get("who") or "—", "kind": kind, "what": label,
                         "cls": cls, "group": grp, "title": title,
                         "project": project, "note": note[:80],
                         "due": r.get("due") or "", "progress": r.get("progress")})
        rows = [x for x in rows if x["ts"]]
        rows.sort(key=lambda x: (x["ts"], x["pid"]), reverse=True)

        people = {}
        kinds = {g: 0 for g, _ in self._TRACE_GROUPS}
        for x in rows:
            p = people.get(x["pid"])
            if not p:
                p = people[x["pid"]] = {"pid": x["pid"], "who": x["who"], "n": 0,
                                        "dispatch": 0, "read": 0, "ack": 0,
                                        "deliver": 0, "collect": 0}
            p["n"] += 1
            if x["group"] == "ack":
                p["ack"] += 1
                p["read"] += 1        # 已读含确认，跟交付漏斗同口径
            elif x["group"] in p:
                p[x["group"]] += 1
            if x["group"] == "ack":
                kinds["ack"] += 1
                kinds["read"] += 1    # 大类计数与人员计数同一口径
            elif x["group"] in kinds:
                kinds[x["group"]] += 1

        sel = rows
        if who:
            sel = [x for x in sel if x["pid"] == who]
        if group:
            sel = [x for x in sel if x["group"] == group]
        return {
            "window": {"days": days, "since": since, "start": since[:10],
                       "end": datetime.now().date().isoformat()},
            "rows": sel[:limit],
            "total": len(sel), "all": len(rows), "limit": limit,
            "people": sorted(people.values(), key=lambda p: (-p["n"], p["who"])),
            "kinds": [{"g": g, "label": lb, "n": kinds[g]} for g, lb in self._TRACE_GROUPS],
            "who": who, "group": group,
        }

    # 默认流程：五环。**不是定死的枚举**——spec 可以从 kv 覆盖（阶段增减、改名、改 SLA），
    # 机器看不出来的环节（勘察/会签/采购/自检）用 chain_steps 手工推进。
    # 把五环写成常量只是"默认值"，不是"只支持这五种"。
    _CHAIN = (("issue", "下达"), ("claim", "接手"), ("ack", "确认"),
              ("deliver", "交付"), ("accept", "验收"))
    _CHAIN_SLA = {"claim": 1.0, "ack": 1.0, "deliver": 0.0, "accept": 1.0}

    DEFAULT_SPEC = {
        "name": "默认五环",
        "stages": [{"id": "issue", "label": "下达", "sla": 0},
                   {"id": "claim", "label": "接手", "sla": 1},
                   {"id": "ack", "label": "确认", "sla": 1},
                   {"id": "deliver", "label": "交付", "sla": 0},
                   {"id": "accept", "label": "验收", "sla": 1}],
    }

    def chain_spec(self) -> Dict:
        """当前流程定义。存 kv（chain_spec），没配就是默认五环。

        自定义示例（施工）：下达 → 勘察 → 报价 → 施工 → 自检 → 交付 → 验收。
        id 用英文短名，label 随便写；机器认识的四个 id
        （claim/ack/deliver/accept）会自动填时间和人，其余等手工推进。
        """
        raw = self.get_kv("chain_spec", None)
        if not isinstance(raw, dict) or not isinstance(raw.get("stages"), list):
            return {"name": self.DEFAULT_SPEC["name"],
                    "stages": [dict(s) for s in self.DEFAULT_SPEC["stages"]]}
        seen, stages = set(), []
        for s in raw["stages"]:
            if not isinstance(s, dict):
                continue
            sid = str(s.get("id") or "").strip()[:24]
            if not sid or sid in seen:
                continue
            seen.add(sid)
            stages.append({"id": sid,
                           "label": str(s.get("label") or sid)[:12],
                           "sla": float(s.get("sla") or 0)})
        if len(stages) < 2:
            return {"name": self.DEFAULT_SPEC["name"],
                    "stages": [dict(s) for s in self.DEFAULT_SPEC["stages"]]}
        return {"name": str(raw.get("name") or "自定义流程")[:20], "stages": stages}

    def set_chain_spec(self, spec: Dict) -> Dict:
        """写入流程定义；返回落盘后的样子（前端直接拿它重画台阶）。"""
        self.put_kv("chain_spec", spec or {})
        return self.chain_spec()

    def add_chain_step(self, post_id: int, stage: str, person: str,
                       who: str = "", note: str = "") -> bool:
        """手工推进一环。这一条是「流程不被判死刑」的关键：
        机器看不出来的环节，由人点一下，人和时间就留在台账上。"""
        stage = (stage or "").strip()[:24]
        if not post_id or not stage or not person:
            return False
        with self._lock:
            cur = self._conn.execute(
                "SELECT 1 FROM chain_steps WHERE post_id=? AND stage=?",
                (int(post_id), stage)).fetchone()
            if cur:                      # 同一环只记一次，重复点不覆盖第一次的责任人
                return False
            self._conn.execute(
                "INSERT INTO chain_steps(post_id, stage, person, who, at, note)"
                " VALUES(?,?,?,?,?,?)",
                (int(post_id), stage, person, who or person,
                 datetime.now().isoformat(timespec="seconds"), (note or "")[:200]))
            self._conn.commit()
        return True

    def del_chain_step(self, post_id: int, stage: str) -> bool:
        """撤掉手工推进（点错了要能退回来，否则人不敢用）。"""
        with self._lock:
            cur = self._conn.execute(
                "DELETE FROM chain_steps WHERE post_id=? AND stage=?",
                (int(post_id), (stage or "").strip()[:24]))
            self._conn.commit()
        return cur.rowcount > 0

    def enterprise_chain(self, days: int = 30, who: str = "", state: str = "") -> Dict:
        """责任链台账：一条下达 = 一条链，每一环都记到人、记到时间。

        跟 IM 的分别不在界面，在数据结构：IM 记「消息」，这里记「承诺」。所以
        - 每一环有**责任人**：谁接手、谁确认、谁交付、谁验收；没人接手时责任回到发布人。
        - 每一环有**停留时长**：下一个动作的时间减这一环的时间；没等到就等于「卡了多久」。
        - 未闭环的链**不随窗口过期**：45 天前发的、到现在没交付的，照样排在最上面。
          窗口只决定「新下达算不算进来」，不决定旧账能不能被看见。

        who / state 在服务端筛（和追踪页同一个理由：前端拿全量再过滤，200 条之后的人筛不出来）。
        """
        days = max(1, min(365, 30 if days is None else int(days)))
        now = datetime.now()
        since = (now - timedelta(days=days)).isoformat(timespec="seconds")
        # 数据库层只看一年，窗口在 Python 里断：因为「已交付未验收」不算闭环，
        # 它不能跟着窗口滑走——那批单子正是要追的
        hard = (now - timedelta(days=max(365, days))).isoformat(timespec="seconds")
        with self._lock:
            rows = [dict(r) for r in self._conn.execute(
                "SELECT p.id AS id, p.gid AS gid, p.ts AS ts, p.sender AS sender,"
                " p.sender_name AS sender_name, p.kind AS kind, p.title AS title,"
                " p.due AS due, p.ref AS ref,"
                " COALESCE(g.project, g.name, '') AS project,"
                " COALESCE(m.shown, p.sender_name, p.sender) AS sender_shown"
                " FROM group_posts p LEFT JOIN groups g ON g.gid=p.gid"
                " LEFT JOIN group_members m ON m.person=p.sender AND m.gid=p.gid"
                " WHERE p.kind IN ('task','doc') AND p.ts>=?"
                " ORDER BY p.ts DESC LIMIT 500", (hard,)).fetchall()]
            ids = [r["id"] for r in rows]
            reads, leads, shown, manual = {}, {}, {}, {}
            if ids:
                q = ("SELECT post_id, person, read_at, ack_at, progress, progress_at"
                     " FROM group_reads WHERE post_id IN (%s)" % ",".join("?" * len(ids)))
                for r in self._conn.execute(q, ids).fetchall():
                    reads.setdefault(r["post_id"], []).append(dict(r))
                q2 = ("SELECT post_id, stage, person, who, at, note FROM chain_steps"
                      " WHERE post_id IN (%s)" % ",".join("?" * len(ids)))
                for r in self._conn.execute(q2, ids).fetchall():
                    manual.setdefault(r["post_id"], []).append(dict(r))
            for r in self._conn.execute(
                    "SELECT gid, person, role, shown FROM group_members").fetchall():
                shown[(r["gid"], r["person"])] = r["shown"] or r["person"]
                if r["role"] == "lead":
                    leads[r["gid"]] = {"pid": r["person"], "who": r["shown"] or r["person"]}

        def name(gid, pid):
            return shown.get((gid, pid)) or pid

        def dt(s):
            try:
                return datetime.fromisoformat(s)
            except (TypeError, ValueError):
                return None

        def gap(a, b):
            x, y = dt(a), dt(b)
            return round(max(0.0, (y - x).total_seconds() / 86400), 2) if x and y else 0.0

        # 流程定义：默认五环，可被 kv 覆盖成任意阶段序列；机器不认识的那些环
        # 由 chain_steps 手工推进，人和时间一样留痕。
        spec = self.chain_spec()
        sids = [s["id"] for s in spec["stages"]]
        labels = {s["id"]: s["label"] for s in spec["stages"]}
        slas = {s["id"]: s["sla"] for s in spec["stages"]}

        chains = []
        for r in rows:
            gid, pid_sender = r["gid"], r["sender"]
            issued = dt(r["ts"])
            if not issued:
                continue
            mine = [x for x in reads.get(r["id"], []) if x["person"] != pid_sender]

            # 接手 = 第一个打开的人。广播给全组时，「谁先点开」就是事实上谁接了单
            claim = None
            for x in sorted(mine, key=lambda y: (y["read_at"] or "~", -1 if y["ack_at"] else 0)):
                if x["read_at"]:
                    claim = x
                    break
            ack = None
            if claim:
                same = [x for x in mine if x["person"] == claim["person"] and x["ack_at"]]
                ack = same[0] if same else None
            # 谁最后动过这一步：责任人不是「第一个打开的人」，是「最后接过手的人」
            worked = [x for x in mine if (x.get("progress") or 0) > 0 and x.get("progress_at")]
            lastwork = max(worked, key=lambda y: y["progress_at"]) if worked else None
            # 交付 = 有人做到 100%。时间取 progress_at，不是第一次打开的时间
            done = [x for x in mine if (x.get("progress") or 0) >= 100 and x.get("progress_at")]
            deliver = min(done, key=lambda y: y["progress_at"]) if done else None
            # 验收 = 组长在交付之后的动作
            accept = None
            lead = leads.get(gid)
            if deliver and lead:
                acts = [x for x in reads.get(r["id"], []) if x["person"] == lead["pid"]
                        and (x["ack_at"] or x["read_at"])
                        and (x["ack_at"] or x["read_at"]) > deliver["progress_at"]]
                if acts:
                    a = min(acts, key=lambda y: y["ack_at"] or y["read_at"])
                    accept = {"person": lead["pid"], "at": a["ack_at"] or a["read_at"]}

            due = dt(r["due"]) if r["due"] else None
            marks = [{"stage": "issue", "pid": pid_sender,
                      "who": r["sender_shown"] or pid_sender, "at": r["ts"]}]
            for st, src in (("claim", claim), ("ack", ack), ("deliver", deliver), ("accept", accept)):
                if not src:
                    continue
                at = src.get("read_at") if st == "claim" else src.get("ack_at") if st == "ack" \
                    else src.get("progress_at") if st == "deliver" else src.get("at")
                if at:
                    marks.append({"stage": st, "pid": src["person"],
                                  "who": name(gid, src["person"]), "at": at})
            # 手工推进的环：机器看不出来（勘察/会签/自检…），由人点一下记进来。
            # 跟自动环放在一起按时间排，流程就不会因为「引擎只认五环」而断在半路。
            for m in manual.get(r["id"], []):
                marks.append({"stage": m["stage"], "pid": m["person"],
                              "who": m["who"] or name(gid, m["person"]),
                              "at": m["at"], "manual": True})
            marks.sort(key=lambda m: m["at"])
            # 时间必须单调：老数据里可能先有进度后有确认，倒序的那一环丢掉，不编顺序
            clean = [marks[0]]
            for m in marks[1:]:
                if m["at"] >= clean[-1]["at"]:
                    clean.append(m)

            # 停在哪一环：交付了但组长没看 = 卡在验收；已交付未验收的链，责任不在干活的人身上
            if deliver:
                cur = "accept"
                accepted = bool(accept)
                cur_at = accept["at"] if accept else deliver["progress_at"]
                if not any(m["stage"] == "deliver" for m in clean):
                    clean.append({"stage": "deliver", "pid": deliver["person"],
                                  "who": name(gid, deliver["person"]),
                                  "at": deliver["progress_at"]})
                if not accepted and lead:
                    # 交付了但组长还没看：这一格要站着人，否则「待验收」只写在角标上，
                    # 台阶上却显示交付还没走完，读起来是两个故事
                    clean.append({"stage": "accept", "pid": lead["pid"],
                                  "who": lead["who"], "at": cur_at})
            elif lastwork or ack:
                # 已经认领/确认/做了一部分，但没交出来：这一环就是「交付」，人=最后动的人
                cur, accepted = "deliver", False
                right = lastwork or ack
                cur_at = right.get("progress_at") or right.get("ack_at")
                clean.append({"stage": "deliver", "pid": right["person"],
                              "who": name(gid, right["person"]), "at": cur_at})
            elif claim:
                cur, accepted, cur_at = "claim", False, claim["read_at"]
            else:
                cur, accepted, cur_at = "issue", False, r["ts"]

            # 流程对齐：spec 比内建四环长（勘察/会签/自检…）时，当前环要被推到
            # 最后一个真正发生过的环上；否则加了环节，台账还是只说「停在交付」，
            # 加出来的台阶就是个摆设。
            if (not accepted and cur != "accept" and clean
                    and clean[-1]["stage"] in sids and cur in sids
                    and sids.index(clean[-1]["stage"]) > sids.index(cur)):
                cur, cur_at = clean[-1]["stage"], clean[-1]["at"]

            steps = []
            now_iso = now.isoformat(timespec="seconds")
            for i, m in enumerate(clean):
                # 最后一格还没走完：停留算到「现在」，不是算到它自己开始的那一刻（那会永远显示 0）
                end = (clean[i + 1]["at"] if i + 1 < len(clean)
                       else (cur_at if accepted else now_iso))
                steps.append({"stage": m["stage"], "who": m["who"], "pid": m["pid"],
                              "at": m["at"], "days": gap(m["at"], end),
                              # 已验收的链没有「当前这一格」，整条都算走完
                              "open": i + 1 == len(clean) and not accepted})

            if accepted and deliver and accept:
                for st in steps:
                    if st["stage"] == "accept":
                        st["days"] = gap(deliver["progress_at"], accept["at"])

            progressed = max([(x.get("progress") or 0) for x in reads.get(r["id"], [])] or [0])
            base = dt(deliver["progress_at"]) if deliver else now
            late_days = round(max(0.0, (base - due).total_seconds() / 86400), 1) if due else 0.0
            if deliver:
                cstate = ("late_done" if late_days > 0 else "done") if accepted else "unverified"
            else:
                cstate = "late" if late_days > 0 else "open"

            # 这一环现在该谁动。没人接手时责任回到发布人：单子发了没指人、也没人接，
            # 那是派活的问题，不是组员的问题——这条是这套台账跟「已读未读」最大的差别
            if cur == "issue":
                owner = {"pid": pid_sender, "who": r["sender_shown"] or pid_sender,
                         "why": "发出去没人接手"}
            elif cur == "accept" and not accepted:
                owner = {"pid": lead["pid"], "who": lead["who"], "why": "交付了没人验收"}
            elif accepted:
                owner = {"pid": lead["pid"] if lead else pid_sender,
                         "who": lead["who"] if lead else (r["sender_shown"] or pid_sender),
                         "why": "已验收闭环"}
            else:
                hit = [m for m in clean if m["stage"] == cur]
                if hit:
                    p = hit[-1]
                    owner = {"pid": p["pid"], "who": p["who"],
                             "why": ("停在「%s」这一环" % labels.get(cur, cur))}
                else:
                    # spec 里排在前面、但还没发生过的环：责任先挂在上一环的人身上，
                    # 并且说清「这一环没人点」——这才是流程卡住的真实样子
                    prev = clean[-1] if clean else {"pid": pid_sender,
                                                    "who": r["sender_shown"] or pid_sender}
                    owner = {"pid": prev["pid"], "who": prev["who"],
                             "why": ("「%s」还没推进（等上一环的人点）"
                                     % labels.get(cur, cur))}

            if r["ts"] < since and accepted:
                continue          # 验收过、又比窗口老：这才是真的结案，不用再占版面

            chains.append({
                "id": r["id"], "gid": gid, "project": r["project"], "title": r["title"],
                "kind": r["kind"], "due": (r["due"] or "")[:10],
                "issued_at": r["ts"], "issued_day": r["ts"][:10],
                "by": {"pid": pid_sender, "who": r["sender_shown"] or pid_sender},
                "owner": owner, "stage": cur, "stage_label": labels.get(cur, cur),
                "steps": steps, "progress": progressed, "accepted": accepted,
                "stall_days": round(max(0.0, (now - (dt(cur_at) or issued)).total_seconds() / 86400), 1),
                "late_days": late_days, "state": cstate,
                "delivered_at": deliver["progress_at"] if deliver else "",
                "aged": r["ts"] < since,          # 比窗口还老、仍没闭环
            })

        for c in chains:
            c["late"] = c["state"] in ("late", "unverified") and c["late_days"] > 0 \
                or c["state"] == "late"
            # 环节超时：按 spec 里给的 SLA 判（默认接手/确认/验收各 1 天，交付看截止日）
            c["stage_late"] = bool(c["state"] not in ("done", "late_done")
                                   and c["stage"] in slas and slas[c["stage"]] > 0
                                   and c["stall_days"] > slas[c["stage"]])
            c["hot"] = c["late"] or c["stage_late"]

        # 人榜：责任按环归人，不按「谁消息多发」归人
        people = {}
        for c in chains:
            o = c["owner"]
            p = people.get(o["pid"]) or people.setdefault(o["pid"], {
                "pid": o["pid"], "who": o["who"], "open": 0, "late": 0,
                "late_days": 0.0, "stuck": 0.0, "unverified": 0, "closed": 0,
                "claim_days": [], "deliver_days": []})
            if c["state"] in ("done", "late_done"):
                p["closed"] += 1
            else:
                p["open"] += 1
                if c["state"] == "late":
                    p["late"] += 1
                    p["late_days"] = round(p["late_days"] + c["late_days"], 1)
                if c["stage"] == "accept":
                    p["unverified"] += 1
                p["stuck"] = round(max(p["stuck"], c["stall_days"]), 1)
        for c in chains:
            by = {s["stage"]: s for s in c["steps"]}
            for st, key in (("claim", "claim_days"), ("deliver", "deliver_days")):
                s = by.get(st)
                if s and not s["open"] and s["days"] > 0 and s["pid"] in people:
                    people[s["pid"]][key].append(s["days"])
        plist = []
        for p in people.values():
            cd, dd = p.pop("claim_days"), p.pop("deliver_days")
            p["claim_avg"] = round(sum(cd) / len(cd), 1) if cd else None
            p["deliver_avg"] = round(sum(dd) / len(dd), 1) if dd else None
            p["load"] = round(p["open"] + p["late"] * 1.5 + p["unverified"], 1)
            plist.append(p)
        plist.sort(key=lambda x: (-x["late"], -x["late_days"], -x["open"], x["who"]))

        # 环节瓶颈：这一段平均走多久。老板问「为什么总体慢」，答案基本在这一列
        bottlenecks = []
        for st in spec["stages"]:
            key, label = st["id"], st["label"]
            got = [s for c in chains for s in c["steps"] if s["stage"] == key]
            # 平均停留**含还在卡着的**：只算「走完的」会把 38 天没交付的那条漏掉，
            # 于是「交付 0.5 天」看起来很快——这正是 KPI 骗人的地方
            spans = [s["days"] for s in got]
            done = [s["days"] for s in got if not s["open"]]
            bottlenecks.append({
                "stage": key, "label": label, "n": len(got),
                "avg_days": round(sum(spans) / len(spans), 1) if spans else None,
                "done_avg": round(sum(done) / len(done), 1) if done else None,
                "max_days": round(max(spans or [0]), 1),
                "open": len([s for s in got if s["open"]]),
            })

        # 一句话结论，只能来自上面的数
        live = [c for c in chains if c["state"] not in ("done", "late_done")]
        late = [c for c in chains if c["state"] == "late"]
        late_done = [c for c in chains if c["state"] == "late_done"]
        unclaimed = [c for c in chains if c["stage"] == "issue"]
        wait = [c for c in chains if c["stage"] == "accept" and not c["accepted"]]
        worst = max(live, key=lambda c: c["stall_days"]) if live else None
        worst_b = max([b for b in bottlenecks if b["avg_days"] is not None],
                      key=lambda b: b["avg_days"], default=None)
        narr = []
        if chains:
            narr.append({"k": "lead", "t": "窗口里 %d 条下达，%d 条已验收闭环、%d 条还开着；"
                         "其中 %d 条已过截止日，合计压了 %.1f 天。"
                         % (len(chains), len(chains) - len(live), len(live), len(late),
                            sum(c["late_days"] for c in late))})
            seg = []
            if unclaimed:
                seg.append("%d 条发出去还没人接手（责任在发布人）" % len(unclaimed))
            if wait:
                seg.append("%d 条交付了没人验收" % len(wait))
            if worst:
                seg.append("卡得最久的是「%s」，停在 %s 手上 %.1f 天（%s）"
                           % (worst["title"][:18], worst["owner"]["who"],
                              worst["stall_days"], worst["stage_label"]))
            if seg:
                narr.append({"k": "warn" if (unclaimed or late or wait) else "", "t": "；".join(seg) + "。"})
            if worst_b and worst_b["avg_days"] > 0:
                narr.append({"k": "note", "t": "全链最慢的一段是「%s」，平均 %s 天——要压总时长，"
                             "先压这一段，不是催最后那个人。"
                             % (worst_b["label"], ("%.1f" % worst_b["avg_days"]).rstrip("0").rstrip("."))})
        else:
            narr.append({"k": "lead", "t": "窗口里还没有下达。发一条任务，这里就会出现它的责任链："
                         "谁接手、谁确认、谁交付、谁验收，每一环都带时间和停留天数。"})

        sel = chains
        if who:
            sel = [c for c in sel if c["owner"]["pid"] == who]
        if state == "late":
            sel = [c for c in sel if c["late"]]
        elif state == "open":
            sel = [c for c in sel if c["state"] not in ("done", "late_done")]
        elif state == "unclaimed":
            sel = [c for c in sel if c["stage"] == "issue"]
        elif state == "unverified":
            sel = [c for c in sel if c["stage"] == "accept" and not c["accepted"]]
        elif state == "done":
            sel = [c for c in sel if c["state"] in ("done", "late_done")]

        return {
            "window": {"days": days, "since": since,
                       "start": since[:10], "end": now.date().isoformat()},
            "stages": [{"key": s["id"], "label": s["label"], "sla": s["sla"]}
                       for s in spec["stages"]],
            "spec": spec,
            "sla": slas,
            "chains": sel, "total": len(sel), "all": len(chains),
            "counts": {
                "all": len(chains), "closed": len(chains) - len(live),
                "open": len(live), "late": len(late), "late_done": len(late_done),
                "unclaimed": len(unclaimed), "unverified": len(wait),
                "late_days": round(sum(c["late_days"] for c in late), 1),
                "aged": len([c for c in chains if c["aged"]]),
            },
            "people": plist, "bottlenecks": bottlenecks, "narrative": narr,
            "who": who, "state": state,
            "generated_at": now.isoformat(timespec="seconds"),
        }

    def enterprise_overview(self, days: int = 7) -> Dict:
        """企业版：多维度汇总。

        这里不做「把计数排成一列」，而是把同一批事实按 时间 / 人 / 项目 / 交付 / 内容
        各切一刀，五张视图互相能对上：趋势里少了的那几天，能在人那一格看到是谁不在；
        项目卡在 50%，能在交付漏斗看到卡在「已读未确认」还是「确认未交付」。
        """
        days = max(1, min(90, 7 if days is None else int(days)))
        base = self.group_console(days)
        today = datetime.now().date()
        start = today - timedelta(days=days - 1)
        since = (datetime.now() - timedelta(days=days)).isoformat(timespec="seconds")
        dts = [(start + timedelta(days=i)).isoformat() for i in range(days)]

        with self._lock:
            ev_daily = [dict(r) for r in self._conn.execute(
                "SELECT substr(e.ts,1,10) d, e.kind k, COUNT(*) n FROM events e"
                " JOIN visits v ON v.vid=e.vid WHERE e.ts>=? AND v.person<>'anon'"
                " GROUP BY d,k", (since,)).fetchall()]
            act_daily = {r["d"]: r["n"] for r in self._conn.execute(
                "SELECT substr(e.ts,1,10) d, COUNT(DISTINCT v.person) n FROM events e"
                " JOIN visits v ON v.vid=e.vid WHERE e.ts>=? AND v.person<>'anon'"
                " GROUP BY d", (since,)).fetchall()}
            post_daily = [dict(r) for r in self._conn.execute(
                "SELECT substr(ts,1,10) d, kind k, COUNT(*) n FROM group_posts"
                " WHERE ts>=? GROUP BY d,k", (since,)).fetchall()]
            read_daily = {r["d"]: r["n"] for r in self._conn.execute(
                "SELECT substr(read_at,1,10) d, COUNT(*) n FROM group_reads"
                " WHERE read_at IS NOT NULL AND read_at>=? GROUP BY d", (since,)).fetchall()}
            ack_daily = {r["d"]: r["n"] for r in self._conn.execute(
                "SELECT substr(ack_at,1,10) d, COUNT(*) n FROM group_reads"
                " WHERE ack_at IS NOT NULL AND ack_at>=? GROUP BY d", (since,)).fetchall()}
            src_rows = [dict(r) for r in self._conn.execute(
                "SELECT owner, category, COUNT(*) n FROM sources GROUP BY owner, category").fetchall()]
            owner_src = {r["owner"]: r["n"] for r in self._conn.execute(
                "SELECT owner, COUNT(*) n FROM sources GROUP BY owner").fetchall()}
            pool_owners = [r["owner"] for r in self._conn.execute(
                "SELECT owner FROM groups WHERE share_pool=1").fetchall()]
            latest_rows = [dict(r) for r in self._conn.execute(
                "SELECT k, v FROM kv WHERE k LIKE 'latest:%'").fetchall()]
            active_days = {r["p"]: r["n"] for r in self._conn.execute(
                "SELECT v.person p, COUNT(DISTINCT substr(e.ts,1,10)) n FROM events e"
                " JOIN visits v ON v.vid=e.vid WHERE e.ts>=? AND v.person<>'anon'"
                " GROUP BY p", (since,)).fetchall()}
            over = self._conn.execute(
                "SELECT COUNT(*) n FROM group_posts WHERE kind IN ('task','doc')"
                " AND due IS NOT NULL AND due<>'' AND due<?",
                (today.isoformat(),)).fetchone()["n"]

        # ---- 时间维度：按天对齐，缺的那天补 0，不能靠「有点才有线」
        def by_day(rows, keymap):
            out = {d: {} for d in dts}
            for r in rows:
                if r["d"] in out:
                    out[r["d"]][keymap(r["k"])] = out[r["d"]].get(keymap(r["k"]), 0) + r["n"]
            return out

        run_map = by_day([r for r in ev_daily if r["k"] in ("run_start", "run")], lambda k: "runs")
        add_map = by_day([r for r in ev_daily if r["k"] in ("add_source", "import_sites")],
                         lambda k: "sources")
        post_map = by_day(post_daily, lambda k: k)
        series = []
        for d in dts:
            series.append({
                "d": d,
                "runs": run_map[d].get("runs", 0),
                "sources": add_map[d].get("sources", 0),
                "read": read_daily.get(d, 0),
                "ack": ack_daily.get(d, 0),
                "digest": post_map[d].get("digest", 0),
                "dispatch": (post_map[d].get("task", 0) + post_map[d].get("doc", 0)),
                "active": act_daily.get(d, 0),
            })

        # ---- 内容维度：信源构成 + 情报来自哪些站
        cat = {}
        for r in src_rows:
            cat[r["category"] or "未分类"] = cat.get(r["category"] or "未分类", 0) + r["n"]
        src_total = sum(owner_src.values())
        shared_total = sum(owner_src.get(o, 0) for o in pool_owners)
        hosts = {}
        for r in latest_rows:
            try:
                items = (json.loads(r["v"]) or {}).get("intel") or []
            except (TypeError, ValueError):
                continue
            for it in items:
                u = it.get("url") or it.get("source_url") or ""
                if not u:
                    continue
                try:
                    h = urlparse(u).netloc.replace("www.", "")
                except ValueError:
                    continue
                if h:
                    hosts[h] = hosts.get(h, 0) + 1

        # ---- 交付维度：下达 → 已读 → 确认 → 交付（漏斗，逐级收缩）
        posts = base["posts"]
        tasks = [p for p in posts if p["kind"] in ("task", "doc")]
        funnel = {
            "dispatched": len(tasks),
            "read": sum(len(p["read"]) for p in tasks),
            "ack": sum(len(p["ack"]) for p in tasks),
            "delivered": len([p for p in posts if p["kind"] == "digest"]),
            "expected": sum(max(0, p["total"] - 1) for p in tasks),
        }

        # ---- 人维度：六个可对比的分量，各自按本次窗口内的最大值为 100 归一
        DIMS = [("collect", "采集"), ("source", "信源"), ("output", "产出"),
                ("collab", "协作"), ("progress", "进度"), ("stable", "出勤")]
        RAW = {"collect": "runs", "source": "sources", "output": "intel",
               "collab": "acks", "progress": "progress", "stable": "active_days"}
        people = []
        for m in base["members"]:
            row = dict(m)
            row["active_days"] = active_days.get(m["person"], 0)
            row["project"] = m.get("group") or ""
            people.append(row)
        for key, _ in DIMS:
            src = RAW[key]
            top = max([p.get(src, 0) or 0 for p in people] or [0])
            for p in people:
                p.setdefault("score", {})[key] = (round(100.0 * (p.get(src, 0) or 0) / top)
                                                  if top else 0)
        W = {"collect": .2, "source": .15, "output": .25, "collab": .2,
             "progress": .1, "stable": .1}
        for p in people:
            p["overall"] = round(sum(p["score"][k] * w for k, w in W.items()))

        # ---- 风险：只列能立刻动手的三类
        silent = [p for p in people if not p["runs"] and not p["intel"]]
        unacked = sorted(people, key=lambda p: -(p.get("unread") or 0))[:5]
        risk = {
            "overdue": over,
            "silent": [{"person": p["person"], "shown": p["shown"]} for p in silent],
            "unread": [{"person": p["person"], "shown": p["shown"], "n": p.get("unread") or 0}
                       for p in unacked if (p.get("unread") or 0) > 0],
            "stalled": [{"project": pj["project"], "progress": pj["progress"]}
                        for pj in base["projects"] if 0 < pj["progress"] < 100],
        }

        # ---- 对比维度：上一个等长窗口。没有「上期」，百分比就没有意义
        prev = self._ent_counts(
            (datetime.now() - timedelta(days=days * 2)).isoformat(timespec="seconds"), since)
        cur = self._ent_counts(since)
        delta = {}
        for key in ("runs", "dispatch", "read", "ack", "digest", "active"):
            a, b = prev.get(key, 0), cur.get(key, 0)
            delta[key] = {"prev": a, "now": b, "diff": b - a,
                          "pct": (round(100.0 * (b - a) / a) if a else None)}

        # ---- 追踪维度：时间线。每个动作都能点回它属于哪个项目
        with self._lock:
            tl_posts = [dict(r) for r in self._conn.execute(
                "SELECT p.ts AS ts, p.sender_name AS who, p.kind AS kind, p.title AS title,"
                " p.due AS due, COALESCE(g.project, g.name, '') AS project"
                " FROM group_posts p LEFT JOIN groups g ON g.gid=p.gid"
                " WHERE p.ts>=? ORDER BY p.ts DESC LIMIT 60", (since,)).fetchall()]
            tl_reads = [dict(r) for r in self._conn.execute(
                "SELECT COALESCE(r.ack_at, r.read_at) AS ts,"
                " COALESCE(m.shown, r.person) AS who,"
                " CASE WHEN r.ack_at IS NOT NULL THEN 'ack' ELSE 'read' END AS kind,"
                " p.title AS title, COALESCE(g.project, g.name, '') AS project,"
                " r.progress AS progress"
                " FROM group_reads r JOIN group_posts p ON p.id=r.post_id"
                " LEFT JOIN groups g ON g.gid=p.gid"
                " LEFT JOIN group_members m ON m.person=r.person AND m.gid=p.gid"
                " WHERE COALESCE(r.ack_at, r.read_at)>=? AND r.person<>p.sender"
                " ORDER BY ts DESC LIMIT 80",
                (since,)).fetchall()]
            tl_events = [dict(r) for r in self._conn.execute(
                "SELECT e.ts AS ts, COALESCE(v.label, v.person, '') AS who, e.kind AS kind,"
                " '' AS title, '' AS project FROM events e JOIN visits v ON v.vid=e.vid"
                " WHERE e.ts>=? AND v.person<>'anon'"
                " AND e.kind IN ('run_start','run','add_source','deliver','dispatch')"
                " ORDER BY e.ts DESC LIMIT 40", (since,)).fetchall()]
        TL = {"task": ("下达", "task"), "doc": ("下达", "task"), "digest": ("交付", "ok"),
              "note": ("留言", ""), "ack": ("确认", "ok"), "read": ("已读", ""),
              "run_start": ("采集", "ok"), "run": ("采集", "ok"),
              "add_source": ("加信源", ""), "deliver": ("交付提炼", "ok"),
              "dispatch": ("下发", "task")}
        timeline = []
        for row in tl_posts + tl_reads + tl_events:
            label, cls = TL.get(row.get("kind") or "", (row.get("kind") or "", ""))
            timeline.append({"ts": row.get("ts") or "", "who": row.get("who") or "—",
                             "what": label, "cls": cls, "title": row.get("title") or "",
                             "project": row.get("project") or "",
                             "progress": row.get("progress")})
        timeline = [x for x in timeline if x["ts"]]
        timeline.sort(key=lambda x: x["ts"], reverse=True)
        timeline = timeline[:70]

        # ---- 汇报维度：把数字写成句子。老板不读表格，读结论
        narrative = []
        busy = [p for p in people if (p.get("runs") or 0) or (p.get("intel") or 0)]
        ack_rate = base["stats"].get("ack_rate", 0)
        rate_txt = ("%d" % ack_rate) if float(ack_rate).is_integer() else ("%.1f" % ack_rate)
        if people:
            narrative.append({
                "k": "lead",
                "t": "%d 人 / %d 个项目：本期采集 %d 轮、下达 %d 条、确认 %d 人次（确认率 %s%%），"
                     "交付 %d 份提炼。"
                     % (len(people), len(base["projects"]), cur["runs"], cur["dispatch"],
                        cur["ack"], rate_txt, cur["digest"]),
            })
        bits = []
        for key, name in (("runs", "采集"), ("dispatch", "下达"), ("ack", "确认"),
                          ("digest", "交付")):
            d0 = delta[key]
            if d0["prev"] == 0 and d0["now"] == 0:
                continue
            if d0["prev"] == 0:
                bits.append("%s %d（上期为 0）" % (name, d0["now"]))
            elif d0["pct"] is None:
                bits.append("%s %d" % (name, d0["now"]))
            else:
                sign = "+" if d0["diff"] > 0 else ""
                bits.append("%s %d → %d（%s%d%%）" % (name, d0["prev"], d0["now"], sign,
                                                     d0["pct"]))
        if bits:
            narrative.append({"k": "delta", "t": "与上一个 %d 天比：" % days + "、".join(bits) + "。"})

        if risk["stalled"]:
            narrative.append({
                "k": "block",
                "t": "卡点：" + "；".join("%s 停在 %d%%" % (x["project"], x["progress"])
                                        for x in risk["stalled"][:3]) + "。",
            })
        if risk["unread"]:
            narrative.append({
                "k": "block",
                "t": "没打开：" + "、".join("%s（%d 条）" % (x["shown"], x["n"])
                                        for x in risk["unread"][:4]) + "。",
            })
        if risk["silent"]:
            narrative.append({
                "k": "block",
                "t": "零产出：" + "、".join(x["shown"] for x in risk["silent"][:4]) + "。",
            })
        if risk["overdue"]:
            narrative.append({"k": "block",
                              "t": "逾期 %d 条任务已过截止日期。" % risk["overdue"]})
        if not narrative:
            narrative.append({"k": "lead", "t": "本窗口内还没有协作记录。"})

        return {
            "org": self.get_kv("org_name") or "企业数据台",
            "window": {"days": days, "start": dts[0] if dts else "",
                       "end": dts[-1] if dts else "", "dates": dts},
            "kpi": {
                "people": len(people),
                "active": sum(1 for p in people if p.get("active_days")),
                "runs": sum(p.get("runs") or 0 for p in people),
                "intel": sum(p.get("intel") or 0 for p in people),
                "delivers": sum(p.get("delivers") or 0 for p in people),
                "ack_rate": base["stats"].get("ack_rate", 0),
                "unread": sum(p.get("unread") or 0 for p in people),
                "overdue": over,
                "sources": src_total,
                "projects": len(base["projects"]),
            },
            "series": series,
            "dims": [{"key": k, "label": v} for k, v in DIMS],
            "people": people,
            "projects": base["projects"],
            "funnel": funnel,
            "content": {
                "sources_total": src_total,
                "shared": shared_total,
                "personal": max(0, src_total - shared_total),
                "categories": sorted([{"name": k, "n": v} for k, v in cat.items()],
                                     key=lambda x: -x["n"])[:10],
                "hosts": sorted([{"host": k, "n": v} for k, v in hosts.items()],
                                key=lambda x: -x["n"])[:10],
            },
            "risk": risk,
            "prev": prev,
            "now": cur,
            "delta": delta,
            "timeline": timeline,
            "narrative": narrative,
            "generated_at": datetime.now().isoformat(timespec="seconds"),
        }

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

    # ------------------------------------------------------------ 令牌与备案
    # 「站主」不是一个界面角色，是一张令牌：谁发的、给谁、什么时候用过、
    # 现在还能不能用，都在这里。追责要追到点，前提是每一次校验都留痕。

    @staticmethod
    def _th(plain: str) -> str:
        return hashlib.sha256(("anlangen::" + (plain or "")).encode("utf-8")).hexdigest()

    def _ledger_path(self) -> str:
        return os.path.join(os.path.dirname(self.db_path) or ".", "token_ledger.jsonl")

    def _ledger_append(self, tid: str, action: str, actor: str = "",
                       ip: str = "", path: str = "", ua: str = "",
                       detail: str = "") -> Dict:
        """追加一条备案。哈希链：每条把上一条的 hash 一起算进去。

        没有链的日志只能证明「我记了」，有链的日志能证明「我没改过」——
        删一行、改一行、调换两行，后面每条的 hash 都对不上。
        """
        now = datetime.now().isoformat(timespec="seconds")
        with self._lock:
            row = self._conn.execute(
                "SELECT hash FROM token_ledger ORDER BY id DESC LIMIT 1").fetchone()
            prev = (row["hash"] if row else "genesis")
            body = json.dumps({"at": now, "tid": tid or "", "action": action,
                               "actor": actor or "", "ip": ip or "", "path": path or "",
                               "ua": (ua or "")[:200], "detail": detail or "",
                               "prev": prev},
                              sort_keys=True, ensure_ascii=False)
            h = hashlib.sha256(body.encode("utf-8")).hexdigest()
            self._conn.execute(
                "INSERT INTO token_ledger(at,tid,action,actor,ip,path,ua,detail,prev,hash)"
                " VALUES(?,?,?,?,?,?,?,?,?,?)",
                (now, tid or "", action, actor or "", ip or "", path or "",
                 (ua or "")[:200], detail or "", prev, h))
            self._conn.commit()
        try:
            with open(self._ledger_path(), "a", encoding="utf-8") as f:
                f.write(body + "\n")
        except OSError:
            pass
        return {"at": now, "hash": h, "prev": prev}

    def token_ensure_legacy(self, plain: str, org: str = "") -> None:
        """把环境变量/文件里的老令牌登记进表，成为「站主令牌」。

        不这么做的话，站主自己那张令牌在台账里是不存在的——一个查不到来处的
        总闸，出事时没法说明是谁在用。
        """
        if not plain:
            return
        h = self._th(plain)
        with self._lock:
            row = self._conn.execute(
                "SELECT tid FROM enterprise_tokens WHERE hash=?", (h,)).fetchone()
            if row:
                return
            self._conn.execute(
                "INSERT INTO enterprise_tokens(tid,label,org,role,hash,prefix,"
                "created_at,created_by,note) VALUES(?,?,?,?,?,?,?,?,?)",
                ("tk_owner", "站主令牌（初始）", org, "owner", h, plain[:4] + "…",
                 datetime.now().isoformat(timespec="seconds"), "system",
                 "来自 ANLANGEN_ADMIN_TOKEN 或 data/admin_token.txt；改动前请先在站主台生成新令牌"))
            self._conn.commit()
        self._ledger_append("tk_owner", "issue", "system", detail="登记初始站主令牌")

    def token_new(self, label: str, org: str = "", role: str = "operator",
                  created_by: str = "tk_owner", note: str = "") -> Dict:
        role = role if role in ("owner", "operator", "viewer") else "operator"
        plain = "anl_" + secrets.token_urlsafe(18)
        tid = "tk_" + secrets.token_hex(4)
        with self._lock:
            self._conn.execute(
                "INSERT INTO enterprise_tokens(tid,label,org,role,hash,prefix,"
                "created_at,created_by,note) VALUES(?,?,?,?,?,?,?,?,?)",
                (tid, (label or "")[:80], (org or "")[:80], role, self._th(plain),
                 plain[:8] + "…", datetime.now().isoformat(timespec="seconds"),
                 created_by, (note or "")[:200]))
            self._conn.commit()
        self._ledger_append(tid, "issue", created_by, detail="生成令牌 role=%s label=%s" % (role, label))
        self._write_backup()
        # 明文只在这里出现一次，之后库里只有哈希
        return {"tid": tid, "token": plain, "label": label, "org": org,
                "role": role, "prefix": plain[:8] + "…"}

    def token_list(self) -> List[Dict]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT tid,label,org,role,prefix,created_at,created_by,last_used,"
                "uses,status,revoked_at,revoked_by,note FROM enterprise_tokens"
                " ORDER BY (status='active') DESC, id DESC").fetchall()
        return [dict(r) for r in rows]

    def token_revoke(self, tid: str, by: str = "tk_owner", reason: str = "") -> bool:
        with self._lock:
            row = self._conn.execute(
                "SELECT tid FROM enterprise_tokens WHERE tid=? AND status='active'",
                (tid,)).fetchone()
            if not row:
                return False
            self._conn.execute(
                "UPDATE enterprise_tokens SET status='revoked', revoked_at=?, revoked_by=?"
                " WHERE tid=?",
                (datetime.now().isoformat(timespec="seconds"), by, tid))
            self._conn.commit()
        self._ledger_append(tid, "revoke", by, detail=("吊销：" + (reason or "未写原因"))[:180])
        self._write_backup()
        return True

    def token_check(self, plain: str, path: str = "", ip: str = "",
                    ua: str = "") -> Optional[Dict]:
        """校验并留痕。成功/失败都记——只记成功的台账，追责时一定会缺那一半。"""
        plain = (plain or "").strip()
        if not plain:
            return None
        h = self._th(plain)
        with self._lock:
            row = self._conn.execute(
                "SELECT tid,label,org,role,status,uses,last_used FROM enterprise_tokens"
                " WHERE hash=?", (h,)).fetchone()
        if not row:
            self._deny_note(ip, path, ua, plain)
            return None
        ident = dict(row)
        if ident["status"] != "active":
            self._ledger_append(ident["tid"], "deny", ip=ip, path=path, ua=ua,
                                detail="令牌已吊销")
            return None
        now = datetime.now()
        with self._lock:
            self._conn.execute(
                "UPDATE enterprise_tokens SET uses=uses+1, last_used=? WHERE tid=?",
                (now.isoformat(timespec="seconds"), ident["tid"]))
            self._conn.commit()
            last = self._conn.execute(
                "SELECT at,path FROM token_ledger WHERE tid=? AND action='use'"
                " ORDER BY id DESC LIMIT 1", (ident["tid"],)).fetchone()
        # 仪表盘每 30 秒轮询一次，全记会把台账淹掉；同一分钟内同一路径只记一条，
        # 次数仍累计在令牌上。时间窗外的、换路径的、换动作的，一条不省。
        same_minute = bool(last and last["path"] == path
                           and last["at"][:16] == now.isoformat(timespec="seconds")[:16])
        if not same_minute:
            self._ledger_append(ident["tid"], "use", ident["label"] or ident["tid"],
                                ip=ip, path=path, ua=ua)
        return {"tid": ident["tid"], "label": ident["label"], "org": ident["org"],
                "role": ident["role"], "legacy": ident["tid"] == "tk_owner"}

    def token_ledger(self, limit: int = 200, tid: str = "", action: str = "") -> List[Dict]:
        q = "SELECT id,at,tid,action,actor,ip,path,ua,detail,prev,hash FROM token_ledger"
        where, args = [], []
        if tid:
            where.append("tid=?")
            args.append(tid)
        if action:
            where.append("action=?")
            args.append(action)
        if where:
            q += " WHERE " + " AND ".join(where)
        q += " ORDER BY id DESC LIMIT ?"
        args.append(max(1, min(2000, int(limit))))
        with self._lock:
            rows = self._conn.execute(q, args).fetchall()
        return [dict(r) for r in rows]

    def token_verify(self) -> Dict:
        """从头重算整条链。返回断在第几条、以及链头 hash。

        这是「可独立校验」的部分：把导出的 JSON 拿到任何一台机器上，
        用同样的算法重算，结果一致才说明中间没被动过。
        """
        with self._lock:
            rows = self._conn.execute(
                "SELECT id,at,tid,action,actor,ip,path,ua,detail,prev,hash"
                " FROM token_ledger ORDER BY id").fetchall()
        prev, n, broken = "genesis", 0, None
        for r in rows:
            body = json.dumps({"at": r["at"], "tid": r["tid"], "action": r["action"],
                               "actor": r["actor"], "ip": r["ip"], "path": r["path"],
                               "ua": r["ua"], "detail": r["detail"], "prev": prev},
                              sort_keys=True, ensure_ascii=False)
            h = hashlib.sha256(body.encode("utf-8")).hexdigest()
            if r["prev"] != prev or h != r["hash"]:
                broken = {"id": r["id"], "at": r["at"], "expect": h,
                          "got": r["hash"], "prev_expect": prev, "prev_got": r["prev"]}
                break
            prev, n = h, n + 1
        return {"ok": broken is None, "checked": n, "total": len(rows),
                "head": prev, "broken": broken}

    def token_export(self) -> Dict:
        with self._lock:
            docs = 0
            try:
                docs = self._conn.execute("SELECT COUNT(*) c FROM library_docs").fetchone()["c"]
            except sqlite3.DatabaseError:
                docs = 0
        return {"kind": "anlangen-token-ledger",
                "exported_at": datetime.now().isoformat(timespec="seconds"),
                "note": "令牌只导出哈希与前缀，不含明文；ledger 用 sha256 链，可离线重算校验",
                "tokens": self.token_list(),
                "ledger": list(reversed(self.token_ledger(2000))),
                "verify": self.token_verify(),
                "docs_count": docs}

    def _deny_note(self, ip: str, path: str, ua: str, plain: str) -> None:
        """失败也要记，但限流：同一 IP 每分钟最多留 20 条，防止被刷爆台账。"""
        now = time.time()
        with self._lock:
            win = getattr(self, "_deny_win", None)
            if win is None:
                win = self._deny_win = {}
            arr = [t for t in win.get(ip or "?", []) if now - t < 60]
            arr.append(now)
            win[ip or "?"] = arr
            skip = len(arr) > 20
        if skip:
            return
        self._ledger_append("", "deny", ip=ip, path=path, ua=ua,
                            detail="未知令牌（前 6 位 %s）" % (plain[:6] + "…"))

    def _write_backup(self) -> None:
        """落一份可交出去对账的备份（不含明文）。"""
        p = os.path.join(os.path.dirname(self.db_path) or ".", "tokens_backup.json")
        try:
            with open(p, "w", encoding="utf-8") as f:
                json.dump(self.token_export(), f, ensure_ascii=False, indent=1)
        except OSError:
            pass

    # ------------------------------------------------------------ 文档库（插件入口）
    def doc_ingest(self, docs: List[Dict], plugin: str = "", version: str = "") -> Dict:
        """插件把归一化后的文档推进来；这里只做去重、分级、留痕。

        指纹优先用正文 sha256（同一份文件换个文件名也能认出来），
        没有正文才退到 URL。重复的只更新、不改 id——追责链挂在 id 上。
        """
        added = updated = skipped = 0
        now = datetime.now().isoformat(timespec="seconds")
        for d in docs or []:
            if not isinstance(d, dict):
                skipped += 1
                continue
            title = str(d.get("title") or "").strip()[:300]
            text = str(d.get("text") or d.get("content") or "")
            url = str(d.get("url") or "").strip()[:600]
            if not (title or text or url):
                skipped += 1
                continue
            fp = str(d.get("fingerprint") or "").strip()
            if not fp:
                seed = text if text else (url or title)
                fp = hashlib.sha256(seed.encode("utf-8")).hexdigest()[:32]
            level = d.get("level") if d.get("level") in ("private", "shared") else "private"
            tags = d.get("tags")
            tags = ",".join(tags) if isinstance(tags, list) else str(tags or "")
            row = {"fp": fp, "title": title, "text": text[:200000], "url": url,
                   "source": str(d.get("source") or d.get("publisher") or "")[:120],
                   "lang": str(d.get("lang") or "")[:20], "level": level,
                   "tags": tags[:200], "published_at": str(d.get("published_at") or "")[:40],
                   "plugin": plugin or str(d.get("plugin") or "")[:80],
                   "plugin_ver": version or str(d.get("plugin_ver") or "")[:40],
                   "words": len(text)}
            with self._lock:
                cur = self._conn.execute("SELECT id FROM library_docs WHERE fp=?", (fp,)).fetchone()
                if cur:
                    self._conn.execute(
                        "UPDATE library_docs SET title=?,text=?,url=?,source=?,lang=?,"
                        "level=?,tags=?,published_at=?,plugin=?,plugin_ver=?,updated_at=?,"
                        "words=? WHERE fp=?",
                        (row["title"], row["text"], row["url"], row["source"], row["lang"],
                         row["level"], row["tags"], row["published_at"], row["plugin"],
                         row["plugin_ver"], now, row["words"], fp))
                    updated += 1
                else:
                    self._conn.execute(
                        "INSERT INTO library_docs(fp,title,text,url,source,lang,level,tags,"
                        "published_at,plugin,plugin_ver,imported_at,updated_at,words)"
                        " VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                        (fp, row["title"], row["text"], row["url"], row["source"], row["lang"],
                         row["level"], row["tags"], row["published_at"], row["plugin"],
                         row["plugin_ver"], now, now, row["words"]))
                    added += 1
                self._conn.commit()
        self._ledger_append("", "ingest", plugin or "plugin", path="/api/library/ingest",
                            detail="文档入库 +%d ~%d / 跳过 %d" % (added, updated, skipped))
        return {"added": added, "updated": updated, "skipped": skipped,
                "total": self.doc_count()}

    def doc_count(self) -> int:
        with self._lock:
            return self._conn.execute("SELECT COUNT(*) c FROM library_docs").fetchone()["c"]

    def doc_list(self, limit: int = 50, level: str = "", q: str = "",
                 with_text: bool = False) -> List[Dict]:
        cols = ("id,title,url,source,lang,level,tags,published_at,plugin,plugin_ver,"
                "imported_at,words")
        if with_text:
            cols += ",text"
        sql = "SELECT " + cols + " FROM library_docs"
        where, args = [], []
        if level:
            where.append("level=?")
            args.append(level)
        if q:
            where.append("(title LIKE ? OR text LIKE ? OR source LIKE ?)")
            args += ["%" + q + "%"] * 3
        if where:
            sql += " WHERE " + " AND ".join(where)
        sql += " ORDER BY id DESC LIMIT ?"
        args.append(max(1, min(500, int(limit))))
        with self._lock:
            return [dict(r) for r in self._conn.execute(sql, args).fetchall()]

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
