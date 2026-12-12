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
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from anlangen.engine import Engine
from anlangen.models import Source, Template
from anlangen.store import Store
from anlangen import __version__

PORT = int(sys.argv[1]) if len(sys.argv) > 1 else 8766
ROOT = os.path.dirname(os.path.abspath(__file__))
WEB = os.path.join(ROOT, "web")

store = Store()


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
        if path == "/api/run":
            days = int(body.get("days", 7))
            use_pro = bool(body.get("use_pro", False))
            offline = bool(body.get("offline", False))
            kw = body.get("keywords") or None
            # 模板：优先按名字取已保存的内置/自定义定义，避免字段丢失
            tdata = body.get("template")
            template = None
            if tdata:
                tname = tdata.get("name", "")
                # 内置模板
                builtins = {"实习": Template.internship, "商机": Template.business,
                            "政策": Template.policy}
                if tname in builtins:
                    template = builtins[tname]()
                else:
                    # 自定义模板从 store 取完整定义
                    for t in store.get_templates():
                        if t.name == tname:
                            template = t
                            break
                if template is None:
                    template = Template.from_dict(tdata)
            else:
                template = Template.internship()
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
    srv = ThreadingHTTPServer(("127.0.0.1", PORT), Handler)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("\n已停止")
        srv.shutdown()


if __name__ == "__main__":
    main()
