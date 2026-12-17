#!/usr/bin/env python3
"""anlangen Web 工作台：标准库 http.server，零依赖。

启动：python server.py [port]
默认：http://127.0.0.1:8766

接口见 docs/API.md。前端在 web/ 目录。
"""

from __future__ import annotations

import base64
import json
import os
import secrets
import sys
import threading
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Optional
from urllib.parse import urlparse, parse_qs

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from anlangen.engine import Engine
from anlangen.models import Source, Template
from anlangen.store import Store
from anlangen import __version__
from anlangen import llm, vision, impact, identity, docparse, source_packs, lqa_bridge
from anlangen.brain import store as brain, learn as brain_learn, model as brain_model, blue as brain_blue

# 云端部署由沙箱注入 PORT；本地仍可用命令行参数指定
PORT = int(os.environ.get("PORT") or (sys.argv[1] if len(sys.argv) > 1 else 8766))
ROOT = os.path.dirname(os.path.abspath(__file__))
WEB = os.path.join(ROOT, "web")
# 桌面安装包：数据放包外（ANLANGEN_DATA_DIR），升级替换 app/ 不碰用户数据
DATA = os.environ.get("ANLANGEN_DATA_DIR") or os.path.join(ROOT, "data")
HOST = (os.environ.get("ANLANGEN_HOST") or "0.0.0.0").strip() or "0.0.0.0"

store = Store()

# 后台真实采集：允许多个「领域任务」并行，各自有独立进度
_jobs = {}                                   # id -> job
_jobs_lock = threading.Lock()
_MAX_PARALLEL = int(os.environ.get("ANLANGEN_MAX_PARALLEL") or 3)
_job_seq = [0]


def _new_job(label: str, days: int, mode: str = "real", owner: str = "") -> str:
    _job_seq[0] += 1
    jid = f"j{_job_seq[0]}"
    with _jobs_lock:
        _jobs[jid] = {
            "id": jid, "label": label or "未命名", "days": days, "mode": mode,
            "owner": owner or "", "running": True, "done": 0, "total": 0, "url": "",
            "error": "", "result": None, "started": datetime.now().strftime("%H:%M:%S"),
            "fetched": 0, "kept": 0,
        }
    return jid


def _job_view(j: dict) -> dict:
    n = len((j.get("result") or {}).get("intel", []) or [])
    return {"id": j["id"], "label": j["label"], "mode": j["mode"],
            "owner": j.get("owner", ""),
            "running": j["running"], "done": j["done"], "total": j["total"],
            "url": j["url"], "error": j["error"], "started": j["started"],
            "finished": not j["running"] and j["result"] is not None,
            "intel": n}

# ---- 模型调用的花钱防护 --------------------------------------------------
# 分享链接是给朋友的：一次 /api/expand 会在你的账号上消耗 token。
# 三条闸门，任何一条触发都不再调模型，而是降级到规则词表（不花钱）：
#   1) 必须在本机配置 key；线上实例默认**拒绝**写入 key（除非显式设了 ANLANGEN_OWNER_TOKEN）
#   2) 全站每日调用总上限（默认 40 次，ANLANGEN_LLM_DAILY_CAP 可改）
#   3) 单个 IP 每日上限（默认 6 次）
_LLM_DAILY_CAP = int(os.environ.get("ANLANGEN_LLM_DAILY_CAP") or 40)
_LLM_IP_CAP = int(os.environ.get("ANLANGEN_LLM_IP_DAILY_CAP") or 6)
_llm_usage = {"date": "", "total": 0, "by_ip": {}}


def _llm_gate(ip: str):
    """返回 (是否允许调用模型, 不允许的原因)。调用前必须过这道闸。"""
    import datetime as _dt
    today = _dt.date.today().isoformat()
    if _llm_usage["date"] != today:
        _llm_usage.update(date=today, total=0, by_ip={})
    if _llm_usage["total"] >= _LLM_DAILY_CAP:
        return False, f"今日模型调用已达全站上限 {_LLM_DAILY_CAP} 次，已降级到规则词表"
    if _llm_usage["by_ip"].get(ip, 0) >= _LLM_IP_CAP:
        return False, f"同一来源今日模型调用已达 {_LLM_IP_CAP} 次，已降级到规则词表"
    return True, ""


def _llm_spend(ip: str):
    _llm_usage["total"] += 1
    _llm_usage["by_ip"][ip] = _llm_usage["by_ip"].get(ip, 0) + 1


def _is_local(ip: str) -> bool:
    return ip in ("127.0.0.1", "::1", "localhost")


def _build_template(tdata):
    """从请求体构造模板，内置优先、自定义从 store 取完整定义。"""
    if not tdata:
        return Template.internship()
    tname = tdata.get("name", "")
    builtins = {"实习": Template.internship, "商机": Template.business,
                "政策": Template.policy}
    if tname in builtins:
        return builtins[tname]()
    # 分类目录里的节点：优先按 id（路径）取——「环节 / 岗位 / 单据」在几十个类别下都叫这个名，
    # 按名字取会拿到别枝的字段模板
    try:
        from anlangen import catalog
        cid = (tdata.get("id") or "").strip()
        cats = catalog.load()
        if cid:
            for c in cats:
                if c["id"] == cid and c["fields"]:
                    return Template(c["name"], c["fields"], c["keywords"], c["description"])
        for c in cats:
            if c["name"] == tname and c["fields"]:
                return Template(c["name"], c["fields"], c["keywords"], c["description"])
    except Exception:
        pass
    for t in store.get_templates():
        if t.name == tname:
            return t
    return Template.from_dict(tdata)


def _branch_of(tid: str, tname: str = ""):
    """分类树节点 → 给模型的「坐标」：{path, terms}。

    硬约束：这里只允许产出**坐标**，不许把词条当关键词直接返回。
    关键词永远由模型生成；树负责告诉模型「别跑到别的行业去」。
    参数缺失或查不到就返回 None，模型照常扩词，缺的只是行业先验。
    """
    tid = (tid or "").strip()
    tname = (tname or "").strip()
    if not tid and not tname:
        return None
    try:
        from anlangen import catalog
        for c in catalog.load():
            if (tid and c["id"] == tid) or (not tid and tname and c["name"] == tname):
                return {"path": list(c.get("path") or []),
                        "terms": list(c.get("keywords") or [])[:6]}
    except Exception:
        return None
    return None


def _run_real_job(jid, days, use_pro, kw, tdata, owner=""):
    """后台线程：按文档真限速采集整条主链（每个领域一个线程，互不阻塞）。"""
    try:
        engine = Engine(store=store, use_pro=use_pro, offline=False, owner=owner)
        store.owner_context(owner)      # 这次跑出来的审计只给这个人看

        def progress(done, total, url):
            with _jobs_lock:
                j = _jobs.get(jid)
                if j:
                    j["done"] = done
                    j["total"] = total
                    j["url"] = url

        result = engine.run(days=days, template=_build_template(tdata),
                            keywords=kw, real_time=True, progress=progress)
        with _jobs_lock:
            j = _jobs.get(jid) or {}
            j["result"] = result
            j["done"] = j.get("total") or j.get("done")
            j["fetched"] = result.get("sources_visited", j.get("total") or 0)
            j["kept"] = len(result.get("intel", []) or [])
        # 日报与最新结果按人存放：分享链接后，别人看到的是他自己那次的结果
        try:
            store.put_kv("latest:" + (owner or "self"), result)
            if result.get("report"):
                store.put_kv("report:" + (owner or "self"), result["report"])
        except Exception:
            pass
    except Exception as e:
        with _jobs_lock:
            j = _jobs.get(jid)
            if j:
                j["error"] = str(e)
    finally:
        store.owner_context("")
        with _jobs_lock:
            j = _jobs.get(jid)
            if j:
                j["running"] = False


def _visitor(req) -> str:
    """匿名设备号：服务端签发、前端存 localStorage，随请求头或 cookie 带来。

    验签通过的才算「已验证设备」；老的无签名 ID 仍接受，但会在首次登记时
    升级成签名令牌（看板把两者分开计数，不混）。
    """
    raw = (req.headers.get("X-Anlangen-Visitor") or "").strip()
    if not raw:
        raw = _cookie(req, "anl_vid")
    if not raw:
        return "anon"
    v = identity.verify(raw)
    if v:
        return v[:32]
    return raw[:32] if raw.startswith("v-") else "anon"


def _owner(req) -> str:
    """这个请求属于谁：设备号 → 指纹归并后的「人」。

    分享链接后，每个人的信源、日报、日程、任务都按这个 key 隔离；
    站主看板走的是另一套令牌，看的是全站汇总。
    """
    vid = _visitor(req)
    if vid == "anon":
        return "anon"          # 没领身份卡就单独一格，绝不落进站主那一格
    return store.person_of(vid) or vid


def _cookie(req, name: str) -> str:
    for part in (req.headers.get("Cookie") or "").split(";"):
        k, _, val = part.strip().partition("=")
        if k == name:
            return val.strip()
    return ""


# ---- 站主看板的门禁 ------------------------------------------------------
# 别人的手机能打开工作台，但看板里是「谁在用、用了多少」——不能裸奔。
# 令牌来源：环境变量 ANLANGEN_ADMIN_TOKEN；没设就在 data/admin_token.txt 里生成一个，
# 打印到启动日志。看板页输入一次即可（存本机浏览器）。
_admin_token_cache = {}


def admin_token() -> str:
    if _admin_token_cache.get("t"):
        return _admin_token_cache["t"]
    t = (os.environ.get("ANLANGEN_ADMIN_TOKEN") or "").strip()
    if not t:
        p = os.path.join(DATA, "admin_token.txt")
        try:
            if os.path.exists(p):
                t = open(p, encoding="utf-8").read().strip()
            if not t:
                t = secrets.token_urlsafe(9)
                os.makedirs(os.path.dirname(p), exist_ok=True)
                with open(p, "w", encoding="utf-8") as f:
                    f.write(t)
        except Exception:
            t = secrets.token_urlsafe(9)
    _admin_token_cache["t"] = t
    return t


def _auth(req, qs) -> Optional[dict]:
    """令牌即身份：返回这张令牌是谁（owner/operator/viewer），失败返回 None。

    以前只比一个全局字符串，比对完什么都不留。结果是：谁在什么时候用哪个令牌
    打开了哪个接口，事后一条都查不到——真出事，连「有没有人动过」都说不清。
    """
    given = ((qs.get("token") or [""])[0]
             or (req.headers.get("X-Anlangen-Admin") or "")).strip()
    if not given:
        return None
    try:
        ident = store.token_check(given, path=getattr(req, "path", ""),
                                  ip=req.client_address[0],
                                  ua=req.headers.get("User-Agent") or "")
    except Exception:
        ident = None
    if ident:
        return ident
    # 表里没有：可能是老令牌（环境变量/文件存在、还没登记）。登记后再校验一次，
    # 这样既有部署不用改任何东西就能继续用，同时立刻出现在台账里。
    try:
        if secrets.compare_digest(given, admin_token()):
            store.token_ensure_legacy(admin_token())
            return store.token_check(given, path=getattr(req, "path", ""),
                                     ip=req.client_address[0],
                                     ua=req.headers.get("User-Agent") or "")
    except Exception:
        pass
    return None


def _admin_ok(req, qs) -> bool:
    return _auth(req, qs) is not None


def _owner_ok(req, qs) -> Optional[dict]:
    """只有 owner 能看/改令牌本身：operator 能干活，不能发凭据。"""
    ident = _auth(req, qs)
    return ident if ident and ident.get("role") == "owner" else None


def _brain_text(org: str, did) -> str:
    """取本企业文档正文（get_doc 不回正文，这里单独读；按 org 隔离）。"""
    try:
        with brain._conn(org) as c:
            r = c.execute("SELECT text FROM docs WHERE id=?", (int(did),)).fetchone()
        return (r["text"] if r else "") or ""
    except Exception:
        return ""


def _brain_org(ident: dict) -> str:
    """企业大脑归属：令牌上的 org；没填就按令牌身份单独隔离，绝不落到公共桶。"""
    return (ident.get("org") or "").strip() or ("personal:" + (ident.get("tid") or ""))


def _latest_intel() -> int:
    """最后一次采集的提炼条数（所有使用者各自最新一次之和）。"""
    try:
        return store.sum_latest_intel()
    except Exception:
        return 0


def _log_hit(req, path: str):
    try:
        store.touch_visit(_visitor(req), req.headers.get("User-Agent") or "", path)
    except Exception:
        pass

def _norm_url(u: str) -> str:
    """裸域名补 https://，已是完整 URL 的原样返回。"""
    u = (u or "").strip()
    if not u:
        return u
    if u.startswith(("http://", "https://")):
        return u
    return "https://" + u.lstrip("/")


def _load_site_library() -> dict:
    """合并两份网站库，补齐完整 URL 与合规标记。"""
    sites = []
    for fn in ("sites_seed.json", "sites_seed_cn.json"):
        p = os.path.join(DATA, fn)
        if not os.path.exists(p):
            continue
        try:
            d = json.load(open(p, encoding="utf-8"))
        except Exception:
            continue
        for s in d.get("sites", []):
            sites.append({
                "name": s.get("name", ""),
                "url": _norm_url(s.get("url", "")),
                "cat": s.get("cat", "其他"),
                "desc": s.get("desc", ""),
                "use": s.get("use", ""),
                "compliance": s.get("compliance", "ok"),
            })
    # 可达性快照：数据里是「境内直连实测」的结果，标出来避免点到空白页
    hp = os.path.join(DATA, "site_health.json")
    reachable, checked = {}, ""
    if os.path.exists(hp):
        try:
            h = json.load(open(hp, encoding="utf-8"))
            reachable = h.get("reachable", {})
            checked = h.get("checked_at", "")
        except Exception:
            reachable = {}
    for s in sites:
        bare = s["url"].split("://", 1)[-1].rstrip("/")
        s["net_ok"] = reachable.get(s["url"], reachable.get(bare))
    cats = {}
    for s in sites:
        cats[s["cat"]] = cats.get(s["cat"], 0) + 1
    return {"sites": sites, "total": len(sites), "categories": cats,
            "health_checked_at": checked}


class Handler(BaseHTTPRequestHandler):
    def _send(self, code: int, body, ctype: str = "application/json; charset=utf-8",
              extra: dict | None = None):
        data = body.encode("utf-8") if isinstance(body, str) else body
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Headers", "Content-Type, X-Anlangen-Visitor, "
                                                         "X-Anlangen-Admin, X-LLM-Key, X-LLM-Provider, X-LLM-Model")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(data)

    def _download(self, filename: str, body: str, ctype: str):
        self._send(200, body, ctype, {"Content-Disposition": f'attachment; filename="{filename}"'})

    def _json(self, obj, code: int = 200, extra: dict | None = None):
        self._send(code, json.dumps(obj, ensure_ascii=False), extra=extra)

    def _body(self) -> dict:
        try:
            n = int(self.headers.get("Content-Length", 0))
            if n == 0:
                return {}
            return json.loads(self.rfile.read(n).decode("utf-8"))
        except Exception:
            return {}

    def do_GET(self):
        path = urlparse(self.path).path
        qs = parse_qs(urlparse(self.path).query)
        _log_hit(self, path)

        if path in ("/lqa", "/lqa.html"):
            self._static("lqa.html", "text/html; charset=utf-8")
            return
        if path == "/lqa.js":
            self._static("lqa.js", "application/javascript; charset=utf-8")
            return
        if path == "/lqa.css":
            self._static("lqa.css", "text/css; charset=utf-8")
            return
        if path == "/api/lqa/meta":
            self._json(lqa_bridge.meta())
            return
        if path == "/api/lqa/terms":
            client = (qs.get("client") or [""])[0]
            group = (qs.get("group") or [""])[0]
            self._json(lqa_bridge.terms_view(client=client, group=group))
            return
        if path == "/api/lqa/tm":
            self._json({"ok": True, "tm": lqa_bridge.tm_stats()})
            return

        if path in ("/", "/index.html"):
            try:
                with open(os.path.join(WEB, "index.html"), "r", encoding="utf-8") as f:
                    self._send(200, f.read(), "text/html; charset=utf-8")
            except Exception as e:
                self._send(500, f"frontend error: {e}", "text/plain; charset=utf-8")
            return
        if path == "/style.css":
            self._static("style.css", "text/css; charset=utf-8")
            return
        if path == "/app.js":
            self._static("app.js", "application/javascript; charset=utf-8")
            return
        if path in ("/admin", "/admin.html"):
            self._static("admin.html", "text/html; charset=utf-8")
            return
        if path == "/admin.js":
            self._static("admin.js", "application/javascript; charset=utf-8")
            return
        if path in ("/console", "/console.html"):
            self._static("console.html", "text/html; charset=utf-8")
            return
        if path == "/console.js":
            self._static("console.js", "application/javascript; charset=utf-8")
            return
        if path in ("/enterprise", "/enterprise.html"):
            self._static("enterprise.html", "text/html; charset=utf-8")
            return
        if path == "/enterprise.js":
            self._static("enterprise.js", "application/javascript; charset=utf-8")
            return
        if path == "/enterprise.css":
            self._static("enterprise.css", "text/css; charset=utf-8")
            return
        if path in ("/brain", "/brain.html"):
            self._static("brain.html", "text/html; charset=utf-8")
            return
        if path == "/brain.js":
            self._static("brain.js", "application/javascript; charset=utf-8")
            return
        if path == "/brain.css":
            self._static("brain.css", "text/css; charset=utf-8")
            return
        if path in ("/owner", "/owner.html"):
            self._static("owner.html", "text/html; charset=utf-8")
            return
        if path == "/owner.js":
            self._static("owner.js", "application/javascript; charset=utf-8")
            return
        if path == "/owner.css":
            self._static("owner.css", "text/css; charset=utf-8")
            return
        if path == "/api/owner/tokens":
            # 站主台：令牌清单。只给 owner，operator 能干活但不能看到凭据全貌
            ident = _owner_ok(self, qs)
            if not ident:
                self._json({"error": "需要站主令牌（owner）"}, 403)
                return
            self._json({"ok": True, "me": ident, "tokens": store.token_list(),
                        "verify": store.token_verify()})
            return
        if path == "/api/owner/ledger":
            ident = _owner_ok(self, qs)
            if not ident:
                self._json({"error": "需要站主令牌（owner）"}, 403)
                return
            limit = int((qs.get("limit") or ["200"])[0])
            self._json({"ok": True,
                        "rows": store.token_ledger(limit,
                                                   (qs.get("tid") or [""])[0],
                                                   (qs.get("action") or [""])[0]),
                        "verify": store.token_verify()})
            return
        if path == "/api/owner/ledger/export":
            # 备案包：下载一份可离线校验的 JSON（不含任何明文令牌）
            ident = _owner_ok(self, qs)
            if not ident:
                self._json({"error": "需要站主令牌（owner）"}, 403)
                return
            pack = store.token_export()
            store._ledger_append(ident["tid"], "export", ident["label"] or ident["tid"],
                                 path="/api/owner/ledger/export", detail="导出备案包")
            data = json.dumps(pack, ensure_ascii=False, indent=1).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Disposition",
                             'attachment; filename="anlangen-token-ledger.json"')
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
            return
        if path == "/api/library/docs":
            ident = _auth(self, qs)
            if not ident:
                self._json({"error": "需要企业令牌"}, 403)
                return
            self._json({"ok": True, "total": store.doc_count(),
                        "docs": store.doc_list(int((qs.get("limit") or ["50"])[0]),
                                               (qs.get("level") or [""])[0],
                                               (qs.get("q") or [""])[0],
                                               with_text=str((qs.get("full") or [""])[0]).lower()
                                               in ("1", "true", "yes"))})
            return
        if path == "/api/brain/docs":
            # 企业规则大脑（一期）：每个企业独立库，只看自己那家的文档与抽取。
            ident = _auth(self, qs)
            if not ident:
                self._json({"error": "需要企业令牌"}, 403)
                return
            org = _brain_org(ident)
            self._json({"ok": True, "kind": "brain", "uses_llm": False, "egress": "none",
                        "docs": brain.list_docs(org, int((qs.get("limit") or ["50"])[0])),
                        "summary": brain.summary(org)})
            return
        if path == "/api/brain/doc":
            ident = _auth(self, qs)
            if not ident:
                self._json({"error": "需要企业令牌"}, 403)
                return
            try:
                did = int((qs.get("id") or ["0"])[0])
            except ValueError:
                did = 0
            got = brain.get_doc(_brain_org(ident), did)
            if got.get("ok") and str((qs.get("full") or [""])[0]).lower() in ("1", "true", "yes"):
                got["text"] = _brain_text(_brain_org(ident), did)
            self._json(got, 200 if got.get("ok") else 404)
            return
        if path == "/api/brain/signals":
            ident = _auth(self, qs)
            if not ident:
                self._json({"error": "需要企业令牌"}, 403)
                return
            did = (qs.get("doc_id") or [""])[0]
            try:
                didv = int(did) if did else None
            except ValueError:
                didv = None
            self._json(brain.learning_signals(_brain_org(ident), didv))
            return
        if path == "/api/brain/suggest":
            ident = _auth(self, qs)
            if not ident:
                self._json({"error": "需要企业令牌"}, 403)
                return
            try:
                did = int((qs.get("id") or ["0"])[0])
            except ValueError:
                did = 0
            got = brain.suggest_for_doc(_brain_org(ident), did,
                                        int((qs.get("limit") or ["15"])[0]))
            self._json(got, 200 if got.get("ok") else 404)
            return
        if path == "/api/brain/lexicon":
            # 二期：本企业自己长出来的词典/锚点模板（只属于本企业）
            ident = _auth(self, qs)
            if not ident:
                self._json({"error": "需要企业令牌"}, 403)
                return
            org = _brain_org(ident)
            self._json({"ok": True, "lexicon": brain_learn.lexicon(org, int((qs.get("limit") or ["50"])[0])),
                        "layouts": brain_learn.layouts(org, int((qs.get("layouts") or ["20"])[0]))})
            return
        if path == "/api/brain/calibration":
            # 三期：按字段的置信校准表 + 建议自动阈值（只用本企业复核记录）
            ident = _auth(self, qs)
            if not ident:
                self._json({"error": "需要企业令牌"}, 403)
                return
            org = _brain_org(ident)
            field = (qs.get("field") or [""])[0]
            if field:
                self._json(brain_model.calibration_report(org, field))
            else:
                self._json(brain_model.accuracy_report(org))
            return
        if path == "/api/brain/egress":
            # 四期：出站台账 + 哈希链校验（红区为 0 条）
            ident = _auth(self, qs)
            if not ident:
                self._json({"error": "需要企业令牌"}, 403)
                return
            org = _brain_org(ident)
            self._json({"ok": True, "report": brain_blue.egress_report(org),
                        "proof": brain_blue.zero_egress_proof(org),
                        "status": brain_blue.status()})
            return
        if path == "/api/brain/blue/status":
            ident = _auth(self, qs)
            if not ident:
                self._json({"error": "需要企业令牌"}, 403)
                return
            self._json(brain_blue.status())
            return
        if path == "/api/brain/blue/session":
            ident = _auth(self, qs)
            if not ident:
                self._json({"error": "需要企业令牌"}, 403)
                return
            sid = (qs.get("id") or [""])[0]
            with brain._conn(_brain_org(ident)) as c:
                r = c.execute("SELECT id, purpose, status, created_at, masked FROM blue_sessions WHERE id=?",
                              (sid,)).fetchone()
            if not r:
                self._json({"ok": False, "error": "没有这个会话"}, 404)
            else:
                self._json({"ok": True, **brain._row(r)})
            return
        if path == "/api/enterprise/overview":
            # 企业版数据台是付费面，一律要令牌；不给游客看半张表
            if not _admin_ok(self, qs):
                self._json({"error": "需要企业令牌。见 data/admin_token.txt"}, 403)
                return
            days = int((qs.get("days") or ["7"])[0])
            self._json(store.enterprise_overview(max(1, min(90, days))))
            return
        if path == "/api/enterprise/chain":
            # 责任链台账：一条下达 = 一条链。未闭环的老账不随窗口过期，所以上限放到 365 天
            if not _admin_ok(self, qs):
                self._json({"error": "需要企业令牌。见 data/admin_token.txt"}, 403)
                return
            days = int((qs.get("days") or ["30"])[0])
            self._json(store.enterprise_chain(
                max(1, min(365, days)),
                (qs.get("who") or [""])[0], (qs.get("state") or [""])[0]))
            return
        if path == "/api/enterprise/chainspec":
            # 流程是可以改的：五环只是默认值。真实业务流程更长（勘察/会签/自检…），
            # 这里让企业自己定义阶段序列，台架按 spec 画，不再被五个环节锁死。
            if not _admin_ok(self, qs):
                self._json({"error": "需要企业令牌。见 data/admin_token.txt"}, 403)
                return
            self._json({"ok": True, "spec": store.chain_spec(),
                        "default": store.DEFAULT_SPEC})
            return
        if path == "/api/enterprise/trace":
            # 动作流水单独开一口：按人/按类都是在服务端筛，前端不用先拿全量再过滤
            if not _admin_ok(self, qs):
                self._json({"error": "需要企业令牌。见 data/admin_token.txt"}, 403)
                return
            days = int((qs.get("days") or ["7"])[0])
            limit = int((qs.get("limit") or ["300"])[0])
            self._json(store.enterprise_trace(
                max(1, min(90, days)),
                (qs.get("who") or [""])[0], (qs.get("group") or [""])[0],
                max(20, min(600, limit))))
            return
        if path == "/api/console/overview":
            if not _admin_ok(self, qs):
                self._json({"error": "需要管理者令牌。见启动日志或 data/admin_token.txt"}, 403)
                return
            days = int((qs.get("days") or ["7"])[0])
            ov = store.group_console(max(1, min(90, days)))
            ov["usage"] = store.usage(days)
            self._json(ov)
            return
        if path == "/api/group":
            self._json(store.group_of(_owner(self)))
            return
        if path == "/api/group/autojoin":
            # 下发链接里带的组：点开就进，不用先要邀请码再手动加群
            code = (qs.get("code") or [""])[0]
            me = _owner(self)
            shown = (qs.get("shown") or [""])[0]
            if me == "anon":
                self._json({"error": "先领一张身份卡", "in_group": False}, 400)
                return
            got = store.group_join(code, me, shown)
            if got.get("ok"):
                store.log_event(me, "group_join", got["gid"])
            self._json(got, 200 if got.get("ok") else 404)
            return
        if path == "/api/vision/providers":
            # 能「看图」的服务商：前端据此决定先试模型还是直接本地 OCR
            self._json({"providers": [{"id": k, "model": v, "label": vision.VISION_LABELS.get(k, k)}
                                      for k, v in vision.VISION_MODELS.items()]})
            return
        if path == "/api/admin/overview":
            if not _admin_ok(self, qs):
                self._json({"error": "需要站主令牌。见启动日志或 data/admin_token.txt"}, 403)
                return
            st = store.stats(30)
            ov = impact.overview(st, store.get_kv("assumptions"), _latest_intel())
            self._json(ov)
            return
        if path == "/api/admin/export":
            if not _admin_ok(self, qs):
                self._json({"error": "需要站主令牌"}, 403)
                return
            fmt = ((qs.get("fmt") or ["json"])[0] or "json").lower()
            st = store.stats(30)
            ov = impact.overview(st, store.get_kv("assumptions"), _latest_intel())
            stamp = datetime.now().strftime("%Y%m%d")
            if fmt == "md":
                self._download(f"impact-{stamp}.md", impact.markdown(ov),
                               "text/markdown; charset=utf-8")
            elif fmt == "html":
                # 离线展示版：单文件、样式内嵌，双击就能给人看，不依赖服务器
                self._download(f"anlangen-impact-{stamp}.html",
                               impact.html_report(ov, store.tables()),
                               "text/html; charset=utf-8")
            elif fmt == "csv":
                rows = ["kind,count"] + [f"{r['kind']},{r['n']}" for r in st["events"]]
                self._download(f"events-{stamp}.csv", "\n".join(rows),
                               "text/csv; charset=utf-8")
            else:
                data = impact.bundle(st, ov, store.tables())
                self._download(f"impact-{stamp}.json",
                               json.dumps(data, ensure_ascii=False, indent=2),
                               "application/json; charset=utf-8")
            return
        if path == "/api/sources":
            o = _owner(self)
            own = store.get_sources(o)
            merged = store.get_sources(o, include_shared=True)
            mine_urls = {(x.url or "").rstrip("/").lower() for x in own}
            out = []
            for x in merged:
                d = x.to_dict()
                d["shared"] = (x.url or "").rstrip("/").lower() not in mine_urls
                out.append(d)
            self._json({"sources": out})
            return
        if path == "/api/sitegroups":
            self._json({"groups": store.site_groups(_owner(self))})
            return
        if path == "/api/usage":
            # 站主专属：多少人来过、各自做了什么。分享出去的链接看不到这里。
            if not _admin_ok(self, qs):
                self._json({"locked": True, "error": "仅站主可见"})
                return
            self._json(store.usage())
            return
        if path == "/api/crowd":
            # 热度是站主用来挑公共库的，个体视角不给看；只回「你自己贡献了多少」
            mine = store.my_contributions(_visitor(self))
            if not _admin_ok(self, qs):
                self._json({"locked": True, "stats": {}, "items": [],
                            "mine": mine, "note": "热度榜仅站主可见"})
                return
            limit = int((qs.get("limit") or ["120"])[0])
            self._json({"stats": store.contribution_stats(),
                        "items": store.contributions(limit), "mine": mine})
            return
        if path == "/api/calendar":
            o = _owner(self)
            self._json({"blocks": store.get_blocks(o), "todos": store.get_todos("", o)})
            return
        if path == "/api/llm/status":
            st = llm.status()
            st.update({

                "daily_cap": _LLM_DAILY_CAP,
                "ip_cap": _LLM_IP_CAP,
                "used_today": _llm_usage["total"],
            })
            self._json(st)
            return
        if path == "/api/categories":
            # 分类树：前端逐层展开，不一次给两百项下拉
            from anlangen import catalog
            cats = catalog.load()
            self._json({"tree": catalog.tree(), "nodes": len(cats),
                        "leaves": len(catalog.leaves()),
                        "terms": sum(len(c["keywords"]) for c in catalog.leaves())})
            return
        if path == "/api/templates":
            # 模板不再写死三个：分类目录有几个就有几个，现场换 data/categories.json 即换一套
            from anlangen import catalog
            cats = catalog.leaves()      # 只有叶子能当模板：板块/类别没有字段
            from_cat = [Template(c["name"], c["fields"] or ["要点", "时间", "对象"],
                                 c["keywords"], c["description"] or (c["name"] + "模板")).to_dict()
                        for c in cats]
            have = {t["name"] for t in from_cat}
            builtin = [t.to_dict() for t in (Template.internship(), Template.business(),
                                             Template.policy()) if t.name not in have]
            custom = [t.to_dict() for t in store.get_templates()
                      if t.name not in {x["name"] for x in from_cat}]
            self._json({"templates": from_cat + builtin + custom,
                        "custom": custom, "categories": len(from_cat)})
            return
        if path == "/api/report":
            # 每个人只看自己采出来的日报；没有就是空，绝不预置别人的内容
            self._json({"report": store.get_kv("report:" + (_owner(self) or "self"), "")})
            return
        if path == "/api/audit":
            lim = int((qs.get("limit") or ["50"])[0])
            if _admin_ok(self, qs):
                self._json({"audit": store.read_audit(limit=lim)})
            else:
                self._json({"audit": store.read_audit(limit=lim, owner=_owner(self))})
            return
        if path == "/api/health":
            self._json({"ok": True, "version": __version__})
            return
        if path == "/api/sites":
            self._json(_load_site_library())
            return
        if path == "/api/sources/packs":
            self._json({"ok": True, "packs": source_packs.list_packs()})
            return
        if path == "/api/sources/pack":
            c = (qs.get("country") or [""])[0]
            pack = source_packs.load(c)
            if not pack:
                self._json({"ok": False, "error": "没有该国家/地区的信源包"}, 404)
                return
            self._json({"ok": True, "pack": pack})
            return
        if path == "/api/run/status":
            o = _owner(self)
            all_jobs = _admin_ok(self, qs)
            with _jobs_lock:
                views = [_job_view(j) for j in _jobs.values()
                         if all_jobs or j.get("owner", "") == o]
            self._json({"running": any(v["running"] for v in views),
                        "max_parallel": _MAX_PARALLEL, "tasks": views,
                        "fetching": [v["url"] for v in views if v["running"] and v["url"]]})
            return
        if path == "/api/latest":
            got = store.get_kv("latest:" + (_owner(self) or "self"))
            self._json(got or {"intel": [], "empty": True})
            return
        self._json({"error": "not found"}, 404)

    def _static(self, name: str, ctype: str):
        try:
            with open(os.path.join(WEB, name), "r", encoding="utf-8") as f:
                self._send(200, f.read(), ctype)
        except Exception:
            self._send(404, "not found", "text/plain")

    def do_POST(self):
        path = urlparse(self.path).path
        qs = parse_qs(urlparse(self.path).query)
        body = self._body()
        _log_hit(self, "POST " + path)

        if path == "/api/lqa/check":
            r = lqa_bridge.check(body if isinstance(body, dict) else {})
            self._json(r, 200 if r.get("ok") else (400 if r.get("error") else 500))
            return
        if path == "/api/lqa/terms/import":
            r = lqa_bridge.import_terms_csv(
                str(body.get("csv") or body.get("text") or ""),
                client=str(body.get("client") or "").strip(),
                group=str(body.get("group") or "").strip(),
                industry=str(body.get("industry") or "").strip(),
                source=str(body.get("source") or "页面导入").strip())
            self._json(r, 200 if r.get("ok") else 400)
            return
        if path == "/api/lqa/parse":
            r = lqa_bridge.parse_document(str(body.get("name") or ""),
                                          str(body.get("data") or ""))
            self._json(r, 200 if r.get("ok") else 400)
            return
        if path == "/api/lqa/translate":
            byok = {"key": (self.headers.get("X-LLM-Key") or "").strip(),
                    "provider": (self.headers.get("X-LLM-Provider") or "").strip(),
                    "model": (self.headers.get("X-LLM-Model") or "").strip()}
            use_byok = bool(byok["key"])
            if not use_byok and not llm.available():
                self._json({"ok": False, "need_llm": True,
                            "error": "没有可用的模型 Key：配置企业共享 Key，或在页面填自己的 Key（只存当前浏览器）"})
                return
            if not use_byok:
                allow, why = _llm_gate(self.client_address[0])
                if not allow:
                    self._json({"ok": False, "error": why})
                    return
                _llm_spend(self.client_address[0])
            r = lqa_bridge.translate(body if isinstance(body, dict) else {},
                                     override=byok if use_byok else None)
            self._json(r, 200 if r.get("ok") else 400)
            return

        if path == "/api/owner/tokens":
            # 发一张新令牌：明文只回这一次，之后库里只有哈希
            ident = _owner_ok(self, parse_qs(urlparse(self.path).query))
            if not ident:
                self._json({"ok": False, "error": "只有站主令牌（owner）能发令牌"}, 403)
                return
            got = store.token_new(body.get("label") or "未命名令牌",
                                  body.get("org") or "",
                                  body.get("role") or "operator",
                                  created_by=ident["tid"],
                                  note=body.get("note") or "")
            self._json({"ok": True, **got,
                        "warn": "明文只显示这一次，关掉就找不回来；丢了只能吊销重发"})
            return
        if path == "/api/owner/tokens/revoke":
            ident = _owner_ok(self, parse_qs(urlparse(self.path).query))
            if not ident:
                self._json({"ok": False, "error": "只有站主令牌（owner）能吊销"}, 403)
                return
            tid = (body.get("tid") or "").strip()
            if tid == ident["tid"]:
                self._json({"ok": False, "error": "不能吊销当前正在用的这张"}, 400)
                return
            ok = store.token_revoke(tid, ident["tid"], body.get("reason") or "")
            self._json({"ok": ok, "tid": tid,
                        "error": "" if ok else "没有这张令牌，或已吊销"})
            return
        if path == "/api/library/upload":
            # 主站自己的通用解析入库（面向大多数人）：不用插件也能把文件读进文档库。
            # 只做「解析 → 归一化 → 入库」；翻译/LQA 在第二个仓库做，不在这里。
            ident = _auth(self, parse_qs(urlparse(self.path).query))
            if not ident:
                self._json({"ok": False, "error": "需要企业令牌"}, 403)
                return
            files = body.get("files") or []
            if not isinstance(files, list) or not files:
                self._json({"ok": False, "error": "files 必须是非空数组（每项 {name, data}）"}, 400)
                return
            if len(files) > 200:
                self._json({"ok": False, "error": "单次最多 200 个文件"}, 413)
                return
            level = body.get("level") if body.get("level") in ("private", "shared") else "private"
            tags = body.get("tags")
            tags = ",".join(str(t).strip() for t in tags) if isinstance(tags, list) else str(tags or "")
            source = str(body.get("source") or "")[:120]
            docs, skipped = [], []
            for f in files:
                if not isinstance(f, dict):
                    skipped.append({"name": "?", "why": "格式不对"})
                    continue
                name = str(f.get("name") or f.get("filename") or "未命名")[:200]
                raw = f.get("data") or f.get("base64") or ""
                if isinstance(raw, str) and raw.startswith("data:"):
                    raw = raw.split(",", 1)[-1]
                try:
                    blob = base64.b64decode(raw, validate=False)
                except Exception:  # noqa: BLE001
                    skipped.append({"name": name, "why": "base64 解码失败"})
                    continue
                doc, why = docparse.parse_bytes(name, blob)
                if not doc:
                    skipped.append({"name": name, "why": why})
                    continue
                doc["level"] = level
                if tags:
                    doc["tags"] = tags
                if source:
                    doc["source"] = source
                docs.append(doc)
            got = store.doc_ingest(docs, "anlangen-core", __version__) if docs else {
                "added": 0, "updated": 0, "skipped": 0}
            self._json({"ok": True, **got, "files": len(files), "parsed": len(docs),
                        "skipped_files": skipped[:20]})
            return
        if path == "/api/library/ingest":
            # 文档库「最大接口」：给独立插件项目（LQA/翻译/解析）推文档用。
            # 本项目不解析 pdf/docx/字幕，只接收已经归一化的 {title,text,url,lang,level}，
            # 去重、分级、留痕在这里做——两个项目靠这份契约联动，不靠代码耦合。
            ident = _auth(self, parse_qs(urlparse(self.path).query))
            if not ident:
                self._json({"ok": False, "error": "需要企业令牌"}, 403)
                return
            docs = body.get("docs") or body.get("items") or []
            if isinstance(docs, dict):
                docs = [docs]
            if not isinstance(docs, list):
                self._json({"ok": False, "error": "docs 必须是数组"}, 400)
                return
            if len(docs) > 5000:
                self._json({"ok": False, "error": "单次最多 5000 条，请分批"}, 413)
                return
            plugin = body.get("plugin") or {}
            if isinstance(plugin, dict):
                pname, pver = plugin.get("name") or "", plugin.get("version") or ""
            else:
                pname, pver = str(plugin), ""
            got = store.doc_ingest(docs, pname, pver)
            self._json({"ok": True, **got, "by": ident["label"] or ident["tid"]})
            return
        if path == "/api/brain/extract":
            # 一期抽取：确定性规则 + 原文偏移 + 置信分档；不联网、不调模型。
            ident = _auth(self, qs)
            if not ident:
                self._json({"ok": False, "error": "需要企业令牌"}, 403)
                return
            org = _brain_org(ident)
            text, title, filename = "", body.get("title") or "", body.get("filename") or ""
            f = body.get("file")
            if isinstance(f, dict):
                import base64 as _b64
                filename = str(f.get("name") or filename or "未命名")[:200]
                raw = str(f.get("data") or f.get("base64") or "")
                if raw.startswith("data:"):
                    raw = raw.split(",", 1)[-1]
                try:
                    doc, why = docparse.parse_bytes(filename, _b64.b64decode(raw, validate=False))
                except Exception:
                    doc, why = None, "base64 解码失败"
                if not doc:
                    self._json({"ok": False, "error": why or "文件解析失败"}, 400)
                    return
                text = doc.get("text") or ""
                title = title or doc.get("title") or ""
            elif isinstance(body.get("text"), str):
                text = body["text"]
            if not text.strip():
                self._json({"ok": False, "error": "缺少 text（或 file {name, data}）"}, 400)
                return
            if len(text) > 2_000_000:
                self._json({"ok": False, "error": "正文过长（上限 200 万字符），请拆分后提交"}, 413)
                return
            got = brain.extract_doc(org, text, title=title, filename=filename,
                                    by_tid=ident["tid"], by_label=ident.get("label") or "")
            try:
                store._ledger_append(ident["tid"], "brain.extract", ident.get("label") or ident["tid"],
                                     path="/api/brain/extract",
                                     detail="doc=%s fields=%s auto=%s review=%s 零外发" % (
                                         got.get("id"), got.get("stats", {}).get("total"),
                                         got.get("stats", {}).get("auto"),
                                         got.get("stats", {}).get("review")))
            except Exception:
                pass
            self._json(got, 200 if got.get("ok") else 400)
            return
        if path == "/api/brain/review":
            # 人工复核：确认/更正/驳回，每次都记一行本企业标注样本。
            ident = _auth(self, qs)
            if not ident:
                self._json({"ok": False, "error": "需要企业令牌"}, 403)
                return
            org = _brain_org(ident)
            try:
                did = int(body.get("doc_id"))
                eid = int(body.get("id") or body.get("extraction_id"))
            except (TypeError, ValueError):
                self._json({"ok": False, "error": "需要 doc_id 与 id（抽取结果 id）"}, 400)
                return
            got = brain.review(org, did, eid, str(body.get("action") or ""),
                               value=str(body.get("value") or ""),
                               by_tid=ident["tid"], by_label=ident.get("label") or "")
            try:
                if got.get("ok"):
                    store._ledger_append(ident["tid"], "brain.review",
                                         ident.get("label") or ident["tid"],
                                         path="/api/brain/review",
                                         detail="doc=%d id=%d action=%s field=%s" % (
                                             did, eid, got.get("action"), got.get("field")))
            except Exception:
                pass
            self._json(got, 200 if got.get("ok") else 400)
            return
        if path == "/api/brain/accept":
            # 零标注学习：员工整体「采用」一份结果（导出/复制/入单证）即弱确认，不要求逐条标注
            ident = _auth(self, qs)
            if not ident:
                self._json({"ok": False, "error": "需要企业令牌"}, 403)
                return
            try:
                did = int(body.get("doc_id"))
            except (TypeError, ValueError):
                self._json({"ok": False, "error": "需要 doc_id"}, 400)
                return
            got = brain.accept_doc(_brain_org(ident), did, by_tid=ident["tid"],
                                   by_label=ident.get("label") or "")
            try:
                if got.get("ok"):
                    store._ledger_append(ident["tid"], "brain.accept",
                                         ident.get("label") or ident["tid"],
                                         path="/api/brain/accept",
                                         detail="doc=%d accepted=%d promoted=%d" % (
                                             did, got.get("accepted", 0), len(got.get("promoted") or [])))
            except Exception:
                pass
            self._json(got, 200 if got.get("ok") else 400)
            return
        if path == "/api/brain/event":
            # 隐式反馈：点开原文对照 / 忽略字段 / 同一版式再次确认（弱信号，仅入本地学习池）
            ident = _auth(self, qs)
            if not ident:
                self._json({"ok": False, "error": "需要企业令牌"}, 403)
                return
            try:
                did = int(body.get("doc_id"))
            except (TypeError, ValueError):
                self._json({"ok": False, "error": "需要 doc_id"}, 400)
                return
            got = brain.record_event(
                _brain_org(ident), did, str(body.get("event") or ""),
                extraction_id=int(body.get("id") or body.get("extraction_id") or 0),
                field=str(body.get("field") or ""), layout=str(body.get("layout") or ""),
                by_tid=ident["tid"], by_label=ident.get("label") or "")
            self._json(got, 200 if got.get("ok") else 400)
            return
        if path == "/api/brain/teach":
            # 二期：人高亮一段 + 命名 -> 机器归纳锚点，下一次同类文件自动抽
            ident = _auth(self, qs)
            if not ident:
                self._json({"ok": False, "error": "需要企业令牌"}, 403)
                return
            try:
                did = int(body.get("doc_id"))
            except (TypeError, ValueError):
                self._json({"ok": False, "error": "需要 doc_id"}, 400)
                return
            got = brain_learn.teach(_brain_org(ident), did, str(body.get("field") or ""),
                                    str(body.get("label") or ""), str(body.get("value") or ""),
                                    start=body.get("start"), end=body.get("end"))
            self._json(got, 200 if got.get("ok") else 400)
            return
        if path == "/api/brain/sentences":
            # 三期：关键句打分（先验/已学权重），带原文偏移
            ident = _auth(self, qs)
            if not ident:
                self._json({"ok": False, "error": "需要企业令牌"}, 403)
                return
            org = _brain_org(ident)
            text = body.get("text") or ""
            if not text and body.get("doc_id") is not None:
                text = _brain_text(org, body.get("doc_id"))
            if not str(text).strip():
                self._json({"ok": False, "error": "需要 text 或 doc_id"}, 400)
                return
            self._json(brain_model.key_sentences(org, str(text), int(body.get("top") or 5)))
            return
        if path == "/api/brain/sentence_feedback":
            ident = _auth(self, qs)
            if not ident:
                self._json({"ok": False, "error": "需要企业令牌"}, 403)
                return
            try:
                did, idx = int(body.get("doc_id")), int(body.get("idx"))
            except (TypeError, ValueError):
                self._json({"ok": False, "error": "需要 doc_id 与 idx"}, 400)
                return
            got = brain_model.feedback_sentence(_brain_org(ident), did, idx,
                                                int(body.get("label") or 0),
                                                by_tid=ident["tid"],
                                                by_label=ident.get("label") or "")
            self._json(got, 200 if got.get("ok") else 400)
            return
        if path == "/api/brain/classify/train":
            ident = _auth(self, qs)
            if not ident:
                self._json({"ok": False, "error": "需要企业令牌"}, 403)
                return
            org = _brain_org(ident)
            text = str(body.get("text") or "")
            if not text and body.get("doc_id") is not None:
                text = _brain_text(org, body.get("doc_id"))
            got = brain_model.train_classifier(org, text, str(body.get("label") or ""))
            self._json(got, 200 if got.get("ok") else 400)
            return
        if path == "/api/brain/classify":
            ident = _auth(self, qs)
            if not ident:
                self._json({"ok": False, "error": "需要企业令牌"}, 403)
                return
            org = _brain_org(ident)
            text = str(body.get("text") or "")
            if not text and body.get("doc_id") is not None:
                text = _brain_text(org, body.get("doc_id"))
            if not text.strip():
                self._json({"ok": False, "error": "需要 text 或 doc_id"}, 400)
                return
            self._json(brain_model.predict_classifier(org, text))
            return
        if path == "/api/brain/blue/preview":
            # 四期：只做本地脱敏预览，不外发、不记外发台账
            ident = _auth(self, qs)
            if not ident:
                self._json({"ok": False, "error": "需要企业令牌"}, 403)
                return
            text = str(body.get("text") or "")
            if not text.strip():
                self._json({"ok": False, "error": "需要 text"}, 400)
                return
            got = brain_blue.preview(_brain_org(ident), text, str(body.get("purpose") or ""))
            self._json(got, 200 if got.get("ok") else 400)
            return
        if path == "/api/brain/blue/send":
            # 四期：必须逐次授权；airgap 硬拒绝；只发脱敏文本，回填在本地
            ident = _auth(self, qs)
            if not ident:
                self._json({"ok": False, "error": "需要企业令牌"}, 403)
                return
            sid = str(body.get("session_id") or "")
            consent = body.get("consent") is True
            # 企业共享 Key 走环境变量；员工个人 Key 走 BYOK 请求头（不落盘、不共享）
            byok = {"key": (self.headers.get("X-LLM-Key") or "").strip(),
                    "provider": (self.headers.get("X-LLM-Provider") or "").strip(),
                    "model": (self.headers.get("X-LLM-Model") or "").strip()}
            got = brain_blue.send(_brain_org(ident), sid, consent=consent,
                                  purpose=str(body.get("purpose") or ""),
                                  by_who=ident.get("label") or ident["tid"],
                                  override=byok if byok["key"] else None)
            try:
                if got.get("ok"):
                    store._ledger_append(ident["tid"], "brain.blue_send",
                                         ident.get("label") or ident["tid"],
                                         path="/api/brain/blue/send",
                                         detail="session=%s egress_hash=%s" % (
                                             sid, (got.get("egress") or {}).get("hash", "")))
            except Exception:
                pass
            self._json(got, 200 if got.get("ok") else 400)
            return
        if path == "/api/group/create":
            me = _owner(self)
            if me == "anon":
                self._json({"ok": False, "error": "先领一张身份卡再建组"}, 400)
                return
            got = store.group_create(body.get("name") or "我的小组", me,
                                     body.get("shown") or "")
            store.log_event(me, "group_create", got["gid"])
            self._json({"ok": True, **got})
            return
        if path == "/api/group/join":
            me = _owner(self)
            if me == "anon":
                self._json({"ok": False, "error": "先领一张身份卡再加入"}, 400)
                return
            got = store.group_join(body.get("code") or "", me, body.get("shown") or "")
            if got.get("ok"):
                store.log_event(me, "group_join", got["gid"])
            self._json(got, 200 if got.get("ok") else 404)
            return
        if path == "/api/group/post":
            me = _owner(self)
            got = store.group_post(body.get("gid") or "", me,
                                   body.get("shown") or "",
                                   body.get("kind") or "note",
                                   body.get("title") or "", body.get("body") or "",
                                   body.get("link") or "", body.get("due") or "",
                                   body.get("ref") or "")
            if got.get("ok"):
                store.log_event(me, "deliver" if body.get("kind") in ("digest", "doc") else "post",
                                got["id"])
            self._json(got, 200 if got.get("ok") else 400)
            return
        if path == "/api/group/progress":
            me = _owner(self)
            got = store.group_progress(int(body.get("id") or 0), me, int(body.get("pct") or 0))
            if got.get("ok"):
                store.log_event(me, "progress", str(body.get("pct")))
            self._json(got, 200 if got.get("ok") else 400)
            return
        if path == "/api/group/share":
            got = store.group_share_pool(body.get("gid") or "", _owner(self),
                                         bool(body.get("on")))
            self._json(got, 200 if got.get("ok") else 400)
            return
        if path == "/api/group/dispatch":
            me = _owner(self)
            if me == "anon":
                self._json({"ok": False, "error": "先领一张身份卡再下发"}, 400)
                return
            got = store.group_dispatch(me, body.get("shown") or "",
                                       body.get("project") or "",
                                       body.get("title") or "（未命名下达）",
                                       body.get("body") or "", body.get("due") or "",
                                       body.get("kind") or "task")
            if got.get("ok"):
                store.log_event(me, "dispatch", got["code"])
            self._json(got, 200 if got.get("ok") else 400)
            return
        if path == "/api/sitegroups":
            op = body.get("op") or ""
            got = store.site_group_op(op, _owner(self), body.get("name") or "",
                                      body.get("urls") or [], body.get("newname") or "")
            self._json(got, 200 if got.get("ok") else 400)
            return
        if path == "/api/group/read":
            me = _owner(self)
            pid = int(body.get("id") or 0)
            got = store.group_mark(pid, me, bool(body.get("ack")))
            if got.get("ok") and body.get("ack"):
                store.log_event(me, "ack", pid)
            self._json(got, 200 if got.get("ok") else 400)
            return
        if path == "/api/group/digest":
            # 把自己的最新一份日报摘要贴成组内交付（只发摘要，不发全文）
            me = _owner(self)
            gid = body.get("gid") or ""
            latest = store.get_kv("latest:" + me) or {}
            intel = latest.get("intel") or []
            lines = []
            for it in intel[:6]:
                t = it.get("title") or it.get("headline") or ""
                if t:
                    lines.append("· " + str(t)[:80])
            if not lines:
                self._json({"ok": False, "error": "你还没有采集结果，先跑一轮再交付"}, 400)
                return
            title = body.get("title") or ("第 " + str(len(intel)) + " 条情报 · 交付")
            got = store.group_post(gid, me, body.get("shown") or "", "digest",
                                   title, "\n".join(lines), "", "", "daily")
            if got.get("ok"):
                store.log_event(me, "deliver", got["id"])
            self._json(got, 200 if got.get("ok") else 400)
            return

        if path == "/api/sites/import":
            # 批量把网站库条目导入为信源；不做网络探测（避免无网环境误禁用）
            lib = _load_site_library()

            def _k(u: str) -> str:
                return _norm_url(u).rstrip("/").lower()

            exclude = {_k(s["url"]) for s in lib["sites"] if s["compliance"] == "exclude"}
            wanted = body.get("urls")
            include_offline = bool(body.get("include_unreachable"))
            want = {_k(u) for u in wanted} if wanted is not None else None
            picked = [s for s in lib["sites"]
                      if _k(s["url"]) not in exclude and (want is None or _k(s["url"]) in want)]
            # 直连不可达的站（多为境外）默认不进信源：否则每轮采集都要在它们身上空等超时
            offline = [s for s in picked if s.get("net_ok") is False]
            if not include_offline:
                picked = [s for s in picked if s.get("net_ok") is not False]
            o = _owner(self)
            added = 0
            for s in picked:
                src = Source(url=s["url"], category=s["cat"])
                src.orientation = "auto"
                src.enabled = True
                store.put_source(src, o)
                added += 1
            store.log_event(_visitor(self), "import_sites", f"added={added}")
            skipped_ex = len(exclude) if want is None else len(
                {w for w in want if w in exclude})
            store.audit({"event": "import_sites", "added": added,
                         "skipped_excluded": skipped_ex,
                         "skipped_unreachable": len(offline)})
            self._json({"added": added, "total_sources": len(store.get_sources(o)),
                        "skipped_excluded": skipped_ex,
                        "skipped_unreachable": 0 if include_offline else len(offline)})
            return
        if path == "/api/probe":
            url = body.get("url", "")
            engine = Engine(store=store)
            self._json(engine.probe_only(url))
            return
        if path == "/api/sources":
            url = body.get("url", "")
            if not url:
                self._json({"error": "url 必填"}, 400)
                return
            o = _owner(self)
            src = Source(url=url, category=body.get("category", "自定义"))
            engine = Engine(store=store, owner=o)
            info = engine.add_source(src)
            # 众包：记录「有人把这个站加进了信源」，只存匿名计数，不存身份
            try:
                store.record_contribution(_norm_url(src.url), src.category,
                                          visitor=(self.headers.get("X-Anlangen-Visitor") or "")[:32])
                store.log_event(_visitor(self), "add_source", _norm_url(src.url))
            except Exception:
                pass
            self._json(info)
            return
        if path == "/api/sources/bulk":
            # 批量圈定：enable / disable / delete，一次处理选中的多个站
            op = (body.get("op") or "").strip()
            urls = body.get("urls") or []
            if op not in ("enable", "disable", "delete") or not urls:
                self._json({"error": "op 需为 enable/disable/delete 且 urls 非空"}, 400)
                return
            o = _owner(self)
            r = store.bulk(op, urls, o)
            store.audit({"event": "sources_bulk", "op": op, "n": len(urls),
                         "affected": r["affected"]})
            self._json({"ok": True, "op": op, "affected": r["affected"],
                        "total_sources": store.count_sources(o)})
            return

        if path == "/api/run/async":
            # 真实采集：每个「领域」一个独立后台任务，允许并行（默认上限 3 个）
            with _jobs_lock:
                running = sum(1 for j in _jobs.values() if j["running"])
                if running >= _MAX_PARALLEL:
                    self._json({"started": False,
                                "error": f"并行任务已达上限 {_MAX_PARALLEL} 个，等一个跑完再开"})
                    return
            days = int(body.get("days", 7))
            use_pro = bool(body.get("use_pro", False))
            kw = body.get("keywords") or None
            tdata = body.get("template")
            label = (body.get("label") or (tdata or {}).get("name") or "未命名").strip()
            o = _owner(self)
            ready = [x for x in store.get_sources(o) if x.enabled]
            if not ready:
                self._json({"started": False, "need_sources": True,
                            "error": "还没有圈定信源。先去「网站库」按分类挑几个，加入信源再采集。"})
                return
            jid = _new_job(label, days, owner=o)
            store.log_event(_visitor(self), "run_start", f"{label}|{days}d")
            threading.Thread(target=_run_real_job,
                             args=(jid, days, use_pro, kw, tdata, o), daemon=True).start()
            self._json({"started": True, "mode": "real", "id": jid, "label": label,
                        "max_parallel": _MAX_PARALLEL, "sources": len(ready)})
            return
        if path == "/api/tasks/stop":
            jid = (body.get("id") or "").strip()
            o = _owner(self)
            with _jobs_lock:
                j = _jobs.get(jid)
                if not j or (j.get("owner", "") != o and not _admin_ok(self, {})):
                    self._json({"ok": False, "error": "任务不存在"}, 404)
                    return
                j["running"] = False
                j["error"] = j.get("error") or "已手动停止（已抓到的部分保留）"
            self._json({"ok": True, "id": jid})
            return
        if path == "/api/tasks/clear":
            o = _owner(self)
            with _jobs_lock:
                for jid in [k for k, v in _jobs.items()
                            if not v["running"] and v.get("owner", "") == o]:
                    _jobs.pop(jid, None)
                left = [_job_view(j) for j in _jobs.values() if j.get("owner", "") == o]
            self._json({"ok": True, "tasks": left})
            return
        if path == "/api/run":
            # 演示采集：内置样例页，秒级出结果，用于展示全链路
            days = int(body.get("days", 7))
            use_pro = bool(body.get("use_pro", False))
            offline = bool(body.get("offline", True))
            kw = body.get("keywords") or None
            template = _build_template(body.get("template"))
            o = _owner(self)
            engine = Engine(store=store, use_pro=use_pro, offline=offline, owner=o)
            result = engine.run(days=days, template=template, keywords=kw)
            # 结果按人缓存，不覆盖别人的日报
            try:
                store.put_kv("latest:" + (o or "self"), result)
                if result.get("report"):
                    store.put_kv("report:" + (o or "self"), result["report"])
            except Exception:
                pass
            self._json(result)
            return
        if path == "/api/calendar":
            # 时间段日历 + 待办：一个入口做增删改，避免接口碎片化
            op = (body.get("op") or "").strip()
            o = _owner(self)
            if op == "add_block":
                bid = store.put_block(int(body.get("weekday", 1)), int(body.get("start_hour", 9)),
                                      int(body.get("end_hour", 11)), (body.get("label") or "")
                                      .strip()[:40], o)
                store.log_event(_visitor(self), "add_block", body.get("label") or "")
                self._json({"ok": True, "id": bid, "blocks": store.get_blocks(o)})
            elif op == "del_block":
                self._json({"ok": store.del_block(int(body.get("id", 0)), o),
                            "blocks": store.get_blocks(o)})
            elif op == "add_todo":
                txt = (body.get("text") or "").strip()
                if not txt:
                    self._json({"error": "text 必填"}, 400)
                    return
                date = (body.get("date") or datetime.now().date().isoformat()).strip()
                tid = store.put_todo(date, txt[:200], o)
                store.log_event(_visitor(self), "add_todo", txt[:60])
                self._json({"ok": True, "id": tid, "todos": store.get_todos("", o)})
            elif op == "toggle_todo":
                self._json({"ok": store.toggle_todo(int(body.get("id", 0)),
                                                   bool(body.get("done")), o),
                            "todos": store.get_todos("", o)})
            elif op == "del_todo":
                self._json({"ok": store.del_todo(int(body.get("id", 0)), o),
                            "todos": store.get_todos("", o)})
            else:
                self._json({"error": "op 需为 add_block/del_block/add_todo/toggle_todo/del_todo"}, 400)
            return
        if path == "/api/llm/selftest":
            # 「配了 Key」不等于「能用」：真发一次最小请求，把模型、耗时、样例词拿回来。
            # 大模型借喻是产品形态而不是增强项，所以这条自检必须是硬的——
            # 不接受「available=true」这种只证明环境变量非空的答案。
            byok = {"key": (self.headers.get("X-LLM-Key") or "").strip(),
                    "provider": (self.headers.get("X-LLM-Provider") or "").strip(),
                    "model": (self.headers.get("X-LLM-Model") or "").strip()}
            if not byok["key"] and not llm.available():
                self._json({"ok": False, "error": "没有可用的模型 Key",
                            "hint": "关键词借喻只能由模型完成：填一个自己的 Key"
                                    "（只写进本机浏览器，服务端不保存）"})
                return
            t0 = datetime.now()
            kws = llm.expand_keywords("我想找浙江的国土空间规划实习，最好有截止时间",
                                      "实习", timeout=12.0,
                                      override=byok if byok["key"] else None)
            ms = int((datetime.now() - t0).total_seconds() * 1000)
            if kws:
                self._json({"ok": True, "latency_ms": ms, "count": len(kws),
                            "sample": kws[:5], "byok": bool(byok["key"]),
                            "model": llm._cfg_with(byok if byok["key"] else None)["model"]})
            else:
                self._json({"ok": False, "latency_ms": ms,
                            "error": "调用失败：Key 无效 / 额度用完 / 网络不通 / 模型名不对",
                            "model": llm._cfg_with(byok if byok["key"] else None)["model"]})
            return
        if path == "/api/expand/i18n":
            # 外贸多国多语种扩词：输出 {kw, lang, country}，并附对应国家官方信源包
            intent = (body.get("intent") or "").strip()
            tname = (body.get("template") or "").strip()
            if not intent:
                self._json({"ok": False, "error": "intent 必填"}, 400)
                return
            raw_mkts = body.get("markets") or body.get("countries") or []
            if isinstance(raw_mkts, str):
                raw_mkts = [x for x in raw_mkts.replace("，", ",").split(",") if x.strip()]
            markets = [str(x).strip() for x in raw_mkts if str(x).strip()][:8]
            branch = _branch_of(body.get("template_id") or "", tname)
            byok = {"key": (self.headers.get("X-LLM-Key") or "").strip(),
                    "provider": (self.headers.get("X-LLM-Provider") or "").strip(),
                    "model": (self.headers.get("X-LLM-Model") or "").strip()}
            use_byok = bool(byok["key"])
            if not use_byok and not llm.available():
                self._json({"ok": False, "keywords": [], "source": "none", "need_llm": True,
                            "error": "多语种扩词必须由模型完成，当前没有可用的模型 Key",
                            "hint": "配置企业共享 Key，或在页面填个人 Key（只存本机浏览器）"})
                return
            if not use_byok:
                allow, why = _llm_gate(self.client_address[0])
                if not allow:
                    self._json({"ok": False, "keywords": [], "source": "none",
                                "need_llm": True, "error": why})
                    return
            items = llm.expand_keywords_i18n(
                intent, tname, countries=markets,
                override=byok if use_byok else None, branch=branch)
            if items:
                if not use_byok:
                    _llm_spend(self.client_address[0])
                hit = []
                pack_codes = {p["country"] for p in source_packs.list_packs()}
                for x in items:
                    if x["country"] in pack_codes and x["country"] not in hit:
                        hit.append(x["country"])
                for c in source_packs.resolve_countries(markets):
                    if c not in hit:
                        hit.append(c)
                cfg = llm._cfg_with(byok if use_byok else None)
                self._json({"ok": True, "keywords": items, "source": "llm",
                            "model": cfg["model"], "byok": use_byok,
                            "markets": hit, "sources": source_packs.sources_for(hit),
                            "branch": " › ".join(branch["path"]) if branch else ""})
            else:
                from anlangen.pro import KeywordBorrow
                kb = KeywordBorrow()
                fb = [{"kw": w, "lang": "zh", "country": "GLOBAL"} for w in kb.expand(intent)]
                self._json({"ok": False, "keywords": fb, "source": kb.source,
                            "degraded": "crash", "need_llm": True,
                            "error": "模型调用失败（额度/网络/模型名/返回格式），已临时用规则词兜底",
                            "note": "这批词来自分类词条，不是模型扩词"})
            return
        if path == "/api/expand":
            # 反客为主：把一句自然语言需求扩成「在圈定信源里该找什么」的词表
            intent = (body.get("intent") or "").strip()
            tname = (body.get("template") or "").strip()
            if not intent:
                self._json({"error": "intent 必填"}, 400)
                return
            # 分类树只当坐标：让模型知道在哪个赛道扩词。词本身仍然只由模型生成，
            # 别在这里把 c["keywords"] 当答案返回——那就把卖点（模型扩词）换成了查表。
            branch = _branch_of(body.get("template_id") or "", tname)
            ip = self.client_address[0]
            # BYOK：请求自带 key（浏览器本地保存）→ 花的是调用者自己的额度，与站主无关
            byok = {
                "key": (self.headers.get("X-LLM-Key") or "").strip(),
                "provider": (self.headers.get("X-LLM-Provider") or "").strip(),
                "model": (self.headers.get("X-LLM-Model") or "").strip(),
            }
            use_byok = bool(byok["key"])
            if use_byok:
                kws = llm.expand_keywords(intent, tname, override=byok, branch=branch)
                if kws:
                    self._json({"keywords": kws, "source": "llm", "byok": True,
                                "branch": " › ".join(branch["path"]) if branch else "",
                                "model": llm._cfg_with(byok)["model"]})
                else:
                    from anlangen.pro import KeywordBorrow
                    kb = KeywordBorrow()
                    self._json({"keywords": kb.expand(intent), "source": kb.source,
                                "category": kb.category, "need_llm": True, "degraded": "crash",
                                "note": "你填的 Key 调用失败（额度/网络/模型名）：这批词是崩溃兜底，"
                                        "不是模型借喻；换好 Key 后会自动重跑这一句"})
                return
            # 硬规则：没有模型就**不产出关键词**。
            # 分类词条只在「模型服务崩溃」时兜底，不能当成正常路径——
            # 一旦默认降级，用户拿到的词全是表里抄的，借喻这个卖点就没了。
            if not use_byok and not llm.available():
                self._json({"keywords": [], "source": "none", "need_llm": True,
                            "error": "关键词借喻必须由模型完成，当前没有可用的模型",
                            "hint": "填一个 Key（只存本机浏览器，不花站主钱）后会自动重跑这句；"
                                    "分类词条只在模型服务崩溃时兜底，不作为正常输出"})
                return
            allow, why = _llm_gate(ip) if llm.available() else (False, "")
            kws = None
            if allow:
                kws = llm.expand_keywords(intent, tname, branch=branch)
                if kws:
                    _llm_spend(ip)          # 只有真调用成功才计入配额
            if kws:
                self._json({"keywords": kws, "source": "llm", "model": llm.status().get("model"),
                            "branch": " › ".join(branch["path"]) if branch else "",
                            "used_today": _llm_usage["total"], "daily_cap": _LLM_DAILY_CAP})
            else:
                # 走到这里只有两种情况：配额挡了、或模型调用失败/超时（服务崩溃态）。
                # 这时才允许拿分类词条顶一下，并且必须说清「这是崩溃兜底，不是借喻」。
                from anlangen.pro import KeywordBorrow
                kb = KeywordBorrow()
                fallback = kb.expand(intent)
                note = why or "模型调用失败或超时（服务崩溃态），已用分类词条临时兜底"
                self._json({"keywords": fallback, "source": kb.source,
                            "category": kb.category, "note": note,
                            "need_llm": True, "degraded": "crash",
                            "hint": "这批词来自分类词条，是崩溃时的应急，不是模型解译；恢复后重试"})
            return
        if path == "/api/vision/parse":
            # 截图 → 日程/待办。两条路：BYOK 视觉模型（花调用者自己的钱），
            # 或者前端本地 OCR 出文字后回传 text 走规则解析（零成本、图不出本机）。
            hint = (body.get("hint") or "").strip()[:20]
            img = body.get("image") or ""
            text = body.get("text") or ""
            byok = {"key": (self.headers.get("X-LLM-Key") or "").strip(),
                    "provider": (self.headers.get("X-LLM-Provider") or "").strip(),
                    "model": (self.headers.get("X-LLM-Model") or "").strip()}
            if img:
                if not img.startswith("data:image/"):
                    self._json({"error": "image 需为 data:image/... 的 base64"}, 400)
                    return
                if len(img) > 7_000_000:
                    self._json({"error": "图片太大（>5MB），先压缩或截小一点"}, 400)
                    return
                got = vision.llm_vision(img, byok, hint=hint)
                if got:
                    store.log_event(_visitor(self), "plan_ocr",
                                    f"llm|{got.get('model')}|b{len(got['blocks'])}|t{len(got['todos'])}")
                    self._json(got)
                    return
                if not byok["key"]:
                    self._json({"need_ocr": True, "byok": False,
                                "note": "没配视觉模型 Key，先在本机做 OCR（图片不上传）"})
                    return
                # 有 Key 但模型失败（该服务商无视觉能力/额度/网络）：退回本地 OCR
                if not text:
                    self._json({"need_ocr": True, "byok": True,
                                "note": "模型读图失败，已退回本机 OCR"})
                    return
            if not text.strip():
                self._json({"error": "需要 image 或 text"}, 400)
                return
            got = vision.parse_text(text, hint=hint)
            store.log_event(_visitor(self), "plan_ocr",
                            f"{got['source']}|b{len(got['blocks'])}|t{len(got['todos'])}")
            self._json(got)
            return
        if path == "/api/enterprise/chainspec":
            # 改流程：提交完整 stages 数组。id 用英文短名（claim/ack/deliver/accept
            # 是机器能自动填的四个，其余等人工推进），label 随便写。
            if not _admin_ok(self, parse_qs(urlparse(self.path).query)):
                self._json({"ok": False, "error": "需要企业令牌"}, 403)
                return
            spec = store.set_chain_spec({"name": (body.get("name") or "").strip(),
                                         "stages": body.get("stages") or []})
            # 换流程是会影响所有人看板口径的事，记一笔，出问题能追到谁改的
            store.log_event(_visitor(self), "chain_spec",
                            "|".join(s["id"] for s in spec["stages"])[:120])
            self._json({"ok": True, "spec": spec})
            return
        if path == "/api/enterprise/chain/step":
            # 手工推进一环：机器看不出来的环节靠这一下留痕（人 + 时间 + 备注）。
            # op=del 是撤销——点错了要能退，不然没人敢用。
            if not _admin_ok(self, parse_qs(urlparse(self.path).query)):
                self._json({"ok": False, "error": "需要企业令牌"}, 403)
                return
            pid = int(body.get("chain_id") or body.get("post_id") or 0)
            stage = (body.get("stage") or "").strip()
            person = (body.get("person") or "").strip()
            ok = (store.del_chain_step(pid, stage) if (body.get("op") == "del")
                  else store.add_chain_step(pid, stage, person,
                                            (body.get("who") or "").strip(),
                                            (body.get("note") or "").strip()))
            self._json({"ok": bool(ok), "chain_id": pid, "stage": stage,
                        "why": "" if ok else ("这一环已经记过" if body.get("op") != "del"
                                              else "没有可撤的记录")})
            return
        if path == "/api/enterprise/org":
            if not _admin_ok(self, parse_qs(urlparse(self.path).query)):
                self._json({"ok": False, "error": "需要企业令牌"}, 403)
                return
            name = (body.get("name") or "").strip()[:40]
            store.put_kv("org_name", name)
            self._json({"ok": True, "org": name or "企业数据台"})
            return
        if path == "/api/admin/assumptions":
            if not _admin_ok(self, parse_qs(urlparse(self.path).query)):
                self._json({"error": "需要站主令牌"}, 403)
                return
            cur = store.get_kv("assumptions", {}) or {}
            for k in ("manual_min_per_run", "read_min_per_item", "add_min_per_source"):
                if isinstance(body.get(k), (int, float)):
                    cur[k] = max(0, min(600, body[k]))
            store.put_kv("assumptions", cur)
            self._json({"ok": True, "assumptions": cur})
            return
        if path == "/api/identity":
            # 领一张签名身份卡：设备号由服务端签，指纹用于跨设备号认出同一个人。
            # 这里同时是「唯一真实性」的来源：改一位签名就验不过，记一次 id_tamper。
            raw = ((self.headers.get("X-Anlangen-Visitor") or "").strip()
                   or str(body.get("vid") or "").strip()
                   or _cookie(self, "anl_vid"))
            vid = identity.verify(raw)
            if not vid and raw:
                if raw.startswith("v1."):
                    store.log_event("anon", "id_tamper", raw[:40])
                elif raw.startswith("v-"):
                    vid = raw[:32]            # 老的无签名 ID：接受并升级
            fresh = not vid
            if fresh:
                vid = identity.new_vid()
            got = store.touch_identity(vid, body.get("fp") or {},
                                       identity.ip_hint(self.client_address[0]),
                                       self.headers.get("User-Agent") or "")
            tok = identity.sign(vid)
            store.log_event(vid, "identity",
                            f"new={int(fresh)}|merge={int(got['matched'])}|"
                            f"compat={got['compat']}|dev={got['devices']}")
            self._json({"vid": tok, "person": got["person"], "matched": got["matched"],
                        "compat": got["compat"], "devices": got["devices"],
                        "verified": True, "fresh": fresh},
                       extra={"Set-Cookie": f"anl_vid={tok}; Path=/; Max-Age=31536000; "
                                           "SameSite=Lax"})
            return
        if path == "/api/profile/infer":
            text = body.get("text", "")
            engine = Engine(store=store)
            p = engine.infer_profile(text)
            self._json(p.to_dict())
            return
        if path == "/api/categories":
            # 分类树：前端逐层展开，不一次给两百项下拉
            from anlangen import catalog
            cats = catalog.load()
            self._json({"tree": catalog.tree(), "nodes": len(cats),
                        "leaves": len(catalog.leaves()),
                        "terms": sum(len(c["keywords"]) for c in catalog.leaves())})
            return
        if path == "/api/templates":
            tdata = body.get("template", body)
            try:
                t = Template.from_dict(tdata)
                if not t.name:
                    self._json({"error": "name 必填"}, 400)
                    return
                store.put_template(t)
                self._json({"saved": t.name})
            except Exception as e:
                self._json({"error": str(e)}, 400)
            return
        self._json({"error": "not found"}, 404)

    def do_DELETE(self):
        path = urlparse(self.path).path
        if path == "/api/sources":
            qs = parse_qs(urlparse(self.path).query)
            url = qs.get("url", [""])[0]
            ok = store.remove_source(url, _owner(self))
            self._json({"removed": ok})
            return
        self._json({"error": "not found"}, 404)

    def log_message(self, fmt, *args):
        # 精简日志
        sys.stderr.write("[anlangen] %s - %s\n" % (self.address_string(), fmt % args))


def main():
    # 重定向到文件/管道时 print 会整块缓冲，启动横幅（尤其「未配置模型」这行）
    # 会拖到进程退出才出现，线上日志里等于没打。改成行缓冲。
    try:
        sys.stdout.reconfigure(line_buffering=True)
    except Exception:
        pass
    print("=" * 60)
    print(f" anlangen v{__version__} · Web 工作台")
    print("=" * 60)
    print(f" 打开 http://127.0.0.1:{PORT}")
    print(f" 站主看板 http://127.0.0.1:{PORT}/admin  （令牌：{admin_token()}）")
    print(f" 站主台（令牌/备案）http://127.0.0.1:{PORT}/owner")
    print(f" 数据目录：{DATA}")
    try:
        # 老令牌登记进台账：否则站主自己那张「总闸」在备案里查不到来处
        store.token_ensure_legacy(admin_token())
        print(f" 备案台账：{store.token_verify()['total']} 条，链"
              f"{'完好' if store.token_verify()['ok'] else '已断（请立刻导出核对）'}")
    except Exception as e:
        print(f" 备案台账：初始化失败 {e}")
    if llm.available():
        print(f" 大模型借喻：{llm.status().get('provider')} / {llm.status().get('model')}")
    else:
        # 不阻断启动（离线演示仍要能跑），但这句话必须显眼：
        # 没有模型，关键词只剩词面拆分，那不是这个产品的形态。
        print(" 大模型借喻：未配置 —— 关键词将退化为词面拆分（不是借喻）")
        print("             设置 ANLANGEN_LLM_KEY，或在网页「模型接入」里填自己的 Key")
    print(" Ctrl+C 停止")
    print("=" * 60)
    srv = ThreadingHTTPServer((HOST, PORT), Handler)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("\n已停止")
        srv.shutdown()


if __name__ == "__main__":
    main()
