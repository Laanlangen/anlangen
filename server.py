#!/usr/bin/env python3
"""anlangen Web 工作台：标准库 http.server，零依赖。

启动：python server.py [port]
默认：http://127.0.0.1:8766

接口见 docs/API.md。前端在 web/ 目录。
"""

from __future__ import annotations

import json
import os
import sys
import threading
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from anlangen.engine import Engine
from anlangen.models import Source, Template
from anlangen.store import Store
from anlangen import __version__
from anlangen import llm

# 云端部署由沙箱注入 PORT；本地仍可用命令行参数指定
PORT = int(os.environ.get("PORT") or (sys.argv[1] if len(sys.argv) > 1 else 8766))
ROOT = os.path.dirname(os.path.abspath(__file__))
WEB = os.path.join(ROOT, "web")

store = Store()

# 后台真实采集任务：真限速跑全站，进度通过 /api/run/status 查询
_job = {"running": False, "done": 0, "total": 0, "url": "", "error": "",
        "result": None, "mode": "real", "started": ""}
_job_lock = threading.Lock()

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
    for t in store.get_templates():
        if t.name == tname:
            return t
    return Template.from_dict(tdata)


def _run_real_job(days, use_pro, kw, tdata):
    """后台线程：按文档真限速采集整条主链。"""
    global _job
    try:
        engine = Engine(store=store, use_pro=use_pro, offline=False)
        def progress(done, total, url):
            with _job_lock:
                _job["done"] = done
                _job["total"] = total
                _job["url"] = url
        result = engine.run(days=days, template=_build_template(tdata),
                            keywords=kw, real_time=True, progress=progress)
        with open(os.path.join(ROOT, "data", "latest_result.json"), "w", encoding="utf-8") as f:
            json.dump(result, f, ensure_ascii=False)
        with _job_lock:
            _job["result"] = result
            _job["done"] = _job["total"]
    except Exception as e:
        with _job_lock:
            _job["error"] = str(e)
    finally:
        with _job_lock:
            _job["running"] = False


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
        p = os.path.join(ROOT, "data", fn)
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
    hp = os.path.join(ROOT, "data", "site_health.json")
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
    def _send(self, code: int, body: str, ctype: str = "application/json; charset=utf-8"):
        data = body.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Access-Control-Allow-Origin", "*")
        self.end_headers()
        self.wfile.write(data)

    def _json(self, obj, code: int = 200):
        self._send(code, json.dumps(obj, ensure_ascii=False))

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
        if path == "/api/sources":
            self._json({"sources": [s.to_dict() for s in store.get_sources()]})
            return
        if path == "/api/llm/status":
            st = llm.status()
            owner = os.environ.get("ANLANGEN_OWNER_TOKEN") or ""
            st.update({
                "can_config": _is_local(self.client_address[0]) or bool(owner),
                "daily_cap": _LLM_DAILY_CAP,
                "ip_cap": _LLM_IP_CAP,
                "used_today": _llm_usage["total"],
            })
            self._json(st)
            return
        if path == "/api/templates":
            builtin = [Template.internship().to_dict(), Template.business().to_dict(),
                       Template.policy().to_dict()]
            custom = [t.to_dict() for t in store.get_templates()]
            self._json({"templates": builtin + custom,
                        "custom": custom})
            return
        if path == "/api/report":
            rp = os.path.join(ROOT, "data", "report.md")
            if os.path.exists(rp):
                with open(rp, "r", encoding="utf-8") as f:
                    self._json({"report": f.read()})
            else:
                self._json({"report": "_暂无日报，请先运行采集。_"})
            return
        if path == "/api/audit":
            self._json({"audit": store.read_audit(limit=int(qs.get("limit", [50])[0]))})
            return
        if path == "/api/health":
            self._json({"ok": True, "version": __version__})
            return
        if path == "/api/sites":
            self._json(_load_site_library())
            return
        if path == "/api/run/status":
            with _job_lock:
                self._json({
                    "running": _job["running"], "done": _job["done"],
                    "total": _job["total"], "url": _job["url"],
                    "error": _job["error"], "mode": _job["mode"],
                    "started": _job["started"],
                    "finished": bool(_job["result"] is not None and not _job["running"]),
                })
            return
        if path == "/api/latest":
            rp = os.path.join(ROOT, "data", "latest_result.json")
            if os.path.exists(rp):
                with open(rp, "r", encoding="utf-8") as f:
                    self._json(json.load(f))
            else:
                self._json({"intel": []})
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
        body = self._body()

        if path == "/api/sites/import":
            # 批量把网站库条目导入为信源；不做网络探测（避免无网环境误禁用）
            lib = _load_site_library()
            exclude = {s["url"] for s in lib["sites"] if s["compliance"] == "exclude"}
            wanted = body.get("urls")
            include_offline = bool(body.get("include_unreachable"))
            picked = [s for s in lib["sites"]
                      if s["url"] not in exclude and (wanted is None or s["url"] in wanted)]
            # 直连不可达的站（多为境外）默认不进信源：否则每轮采集都要在它们身上空等超时
            offline = [s for s in picked if s.get("net_ok") is False]
            if not include_offline:
                picked = [s for s in picked if s.get("net_ok") is not False]
            added = 0
            for s in picked:
                src = Source(url=s["url"], category=s["cat"])
                src.orientation = "auto"
                src.enabled = True
                store.put_source(src)
                added += 1
            store.audit({"event": "import_sites", "added": added,
                         "skipped_excluded": len(exclude),
                         "skipped_unreachable": len(offline)})
            self._json({"added": added, "total_sources": len(store.get_sources()),
                        "skipped_excluded": len(exclude),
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
            src = Source(url=url, category=body.get("category", "自定义"))
            engine = Engine(store=store)
            info = engine.add_source(src)
            self._json(info)
            return
        if path == "/api/run/async":
            # 真实采集：后台按文档真限速跑全站，立即返回，前端轮询 /api/run/status
            with _job_lock:
                if _job["running"]:
                    self._json({"started": False, "error": "已有采集任务在运行"})
                    return
                _job.update({"running": True, "done": 0, "total": 0, "url": "",
                             "error": "", "result": None, "mode": "real",
                             "started": datetime.now().isoformat()})
            days = int(body.get("days", 7))
            use_pro = bool(body.get("use_pro", False))
            kw = body.get("keywords") or None
            tdata = body.get("template")
            threading.Thread(target=_run_real_job,
                             args=(days, use_pro, kw, tdata), daemon=True).start()
            self._json({"started": True, "mode": "real"})
            return
        if path == "/api/run":
            # 演示采集：内置样例页，秒级出结果，用于展示全链路
            days = int(body.get("days", 7))
            use_pro = bool(body.get("use_pro", False))
            offline = bool(body.get("offline", True))
            kw = body.get("keywords") or None
            template = _build_template(body.get("template"))
            engine = Engine(store=store, use_pro=use_pro, offline=offline)
            result = engine.run(days=days, template=template, keywords=kw)
            # 缓存最近一次结果，供工作台首屏展示（也是 README 截图的来源）
            try:
                with open(os.path.join(ROOT, "data", "latest_result.json"), "w", encoding="utf-8") as f:
                    json.dump(result, f, ensure_ascii=False)
            except Exception:
                pass
            self._json(result)
            return
        if path == "/api/llm/config":
            # 运行时配置模型：填 key 即可用，不必重新部署（配置只落在 data/llm_config.json）
            # 安全闸：线上实例默认**拒绝**写入 key —— 否则拿到分享链接的任何人
            # 都能把你的 key 配上去，然后不断调用花你的钱。
            owner = os.environ.get("ANLANGEN_OWNER_TOKEN") or ""
            if not _is_local(self.client_address[0]):
                token = self.headers.get("X-Anlangen-Owner") or ""
                if not owner or token != owner:
                    self._json({"error": "线上实例不接受远程写入模型密钥。"
                                         "请在本机配置（或在部署环境设置 ANLANGEN_LLM_KEY）。",
                                "can_config": False}, 403)
                    return
            provider = (body.get("provider") or "").strip()
            key = (body.get("key") or "").strip()
            model = (body.get("model") or "").strip()
            if not provider and not key and not model:
                self._json({"error": "provider / key / model 至少给一个"}, 400)
                return
            if provider and provider not in llm.PRESETS:
                self._json({"error": f"未知 provider：{provider}",
                            "providers": list(llm.PRESETS)}, 400)
                return
            llm.save_config(provider=provider, key=key, model=model)
            st = llm.status()
            store.audit({"event": "llm_config", "provider": st["provider"],
                         "model": st["model"], "key_tail": st["key_tail"]})
            self._json(st)
            return
        if path == "/api/expand":
            # 反客为主：把一句自然语言需求扩成「在圈定信源里该找什么」的词表
            intent = (body.get("intent") or "").strip()
            tname = (body.get("template") or "").strip()
            if not intent:
                self._json({"error": "intent 必填"}, 400)
                return
            ip = self.client_address[0]
            # BYOK：请求自带 key（浏览器本地保存）→ 花的是调用者自己的额度，与站主无关
            byok = {
                "key": (self.headers.get("X-LLM-Key") or "").strip(),
                "provider": (self.headers.get("X-LLM-Provider") or "").strip(),
                "model": (self.headers.get("X-LLM-Model") or "").strip(),
            }
            use_byok = bool(byok["key"])
            if use_byok:
                kws = llm.expand_keywords(intent, tname, override=byok)
                if kws:
                    self._json({"keywords": kws, "source": "llm", "byok": True,
                                "model": llm._cfg_with(byok)["model"]})
                else:
                    from anlangen.pro import KeywordBorrow
                    self._json({"keywords": KeywordBorrow().expand(intent), "source": "rule",
                                "note": "你填的 Key 调用失败（额度/网络/模型名），已降级到规则词表"})
                return
            allow, why = _llm_gate(ip) if llm.available() else (False, "")
            kws = None
            if allow:
                kws = llm.expand_keywords(intent, tname)
                if kws:
                    _llm_spend(ip)          # 只有真调用成功才计入配额
            if kws:
                self._json({"keywords": kws, "source": "llm", "model": llm.status().get("model"),
                            "used_today": _llm_usage["total"], "daily_cap": _LLM_DAILY_CAP})
            else:
                from anlangen.pro import KeywordBorrow
                fallback = KeywordBorrow().expand(intent)
                if why:
                    note = why
                elif llm.available():
                    note = "模型调用失败或超时，已降级到规则词表"
                else:
                    note = "未配置模型密钥，已用规则词表降级"
                self._json({"keywords": fallback, "source": "rule", "note": note})
            return
        if path == "/api/profile/infer":
            text = body.get("text", "")
            engine = Engine(store=store)
            p = engine.infer_profile(text)
            self._json(p.to_dict())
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
            ok = store.remove_source(url)
            self._json({"removed": ok})
            return
        self._json({"error": "not found"}, 404)

    def log_message(self, fmt, *args):
        # 精简日志
        sys.stderr.write("[anlangen] %s - %s\n" % (self.address_string(), fmt % args))


def main():
    print("=" * 60)
    print(f" anlangen v{__version__} · Web 工作台")
    print("=" * 60)
    print(f" 打开 http://127.0.0.1:{PORT}")
    print(f" 数据目录：{os.path.join(ROOT, 'data')}")
    print(" Ctrl+C 停止")
    print("=" * 60)
    srv = ThreadingHTTPServer(("0.0.0.0", PORT), Handler)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("\n已停止")
        srv.shutdown()


if __name__ == "__main__":
    main()
