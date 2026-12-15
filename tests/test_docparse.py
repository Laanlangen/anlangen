from __future__ import annotations

import base64
import io
import json
import os
import sys
import tempfile
import threading
import unittest
import urllib.request
import zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from anlangen import docparse  # noqa: E402

# server.py 会把 sys.argv[1] 当端口；unittest 的模块名参数得先摘掉
sys.argv = [sys.argv[0]]

import server  # noqa: E402
from anlangen.store import Store  # noqa: E402
from http.server import ThreadingHTTPServer  # noqa: E402


def _docx_bytes(paras):
    body = "".join('<w:p><w:r><w:t>%s</w:t></w:r></w:p>' % p for p in paras)
    xml = ('<?xml version="1.0"?><w:document xmlns:w="http://schemas.openxmlformats.org/'
           'wordprocessingml/2006/main"><w:body>%s</w:body></w:document>' % body)
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w") as z:
        z.writestr("word/document.xml", xml)
    return b.getvalue()


class TestDocParse(unittest.TestCase):
    def test_txt(self):
        d, why = docparse.parse_bytes("巴西新规.txt", "Portaria 384/2020\n注册周期 90 天".encode())
        self.assertTrue(d, why)
        self.assertEqual(d["title"], "巴西新规")
        self.assertIn("384/2020", d["text"])

    def test_html_strips_script_and_title(self):
        html = ("<html><head><title>INMETRO 公告</title><style>a{color:red}</style></head>"
                "<body><h1>Portaria</h1><p>正文&nbsp;内容</p><script>var x=1</script></body></html>")
        d, _ = docparse.parse_bytes("p.html", html.encode())
        self.assertEqual(d["title"], "INMETRO 公告")
        self.assertIn("正文 内容", d["text"])
        self.assertNotIn("var x", d["text"])
        self.assertNotIn("color", d["text"])

    def test_docx(self):
        d, why = docparse.parse_bytes("a.docx", _docx_bytes(["第一段", "第二段 384/2020"]))
        self.assertTrue(d, why)
        self.assertIn("第一段", d["text"])
        self.assertIn("384/2020", d["text"])

    def test_srt(self):
        raw = "1\n00:00:01,000 --> 00:00:02,000\nHello <b>world</b>\n"
        d, _ = docparse.parse_bytes("a.srt", raw.encode())
        self.assertEqual(d["text"], "Hello world")

    def test_unsupported_and_empty(self):
        d, why = docparse.parse_bytes("x.bin", b"\x00\x01")
        self.assertIsNone(d)
        self.assertIn("不支持", why)
        d2, why2 = docparse.parse_bytes("e.txt", b"   ")
        self.assertIsNone(d2)
        self.assertIn("正文为空", why2)


class TestUploadHTTP(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.dir = tempfile.mkdtemp()
        cls.saved_store = server.store
        server.store = Store(os.path.join(cls.dir, "t.db"))
        cls.srv = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        cls.port = cls.srv.server_address[1]
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()
        cls._old_env = os.environ.get("ANLANGEN_ADMIN_TOKEN")
        os.environ["ANLANGEN_ADMIN_TOKEN"] = "upload-test-token"
        server._admin_token_cache.clear()

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()
        server.store.close()
        server.store = cls.saved_store
        if cls._old_env is None:
            os.environ.pop("ANLANGEN_ADMIN_TOKEN", None)
        else:
            os.environ["ANLANGEN_ADMIN_TOKEN"] = cls._old_env
        server._admin_token_cache.clear()

    def _post(self, path, obj, token="upload-test-token"):
        req = urllib.request.Request(
            "http://127.0.0.1:%d%s" % (self.port, path),
            data=json.dumps(obj).encode(), method="POST",
            headers={"Content-Type": "application/json", "X-Anlangen-Admin": token})
        try:
            with urllib.request.urlopen(req, timeout=10) as r:
                return r.status, json.loads(r.read().decode())
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read().decode() or "{}")

    def test_requires_token(self):
        st, _ = self._post("/api/library/upload", {"files": []}, token="bad")
        self.assertEqual(st, 403)

    def test_upload_parse_and_dedupe(self):
        b64 = base64.b64encode("Portaria 384/2020 注册周期 90 天".encode()).decode()
        st, got = self._post("/api/library/upload", {
            "files": [{"name": "巴西新规.txt", "data": b64},
                      {"name": "图.bin", "data": base64.b64encode(b"x").decode()}],
            "tags": "政策,巴西", "level": "private"})
        self.assertEqual(st, 200, got)
        self.assertEqual(got["added"], 1)
        self.assertEqual(got["parsed"], 1)
        self.assertEqual(len(got["skipped_files"]), 1)
        self.assertEqual(got["skipped_files"][0]["why"].startswith("不支持"), True)
        # 同正文换个名字再传 → 只更新不新增
        b64b = base64.b64encode("Portaria 384/2020 注册周期 90 天".encode()).decode()
        st2, got2 = self._post("/api/library/upload", {
            "files": [{"name": "改名.txt", "data": b64b}]})
        self.assertEqual(st2, 200)
        self.assertEqual(got2["added"], 0)
        self.assertEqual(got2["updated"], 1)

    def test_docs_full_returns_text(self):
        b64 = base64.b64encode(b"Registro 90 dias").decode()
        self._post("/api/library/upload", {"files": [{"name": "pt.txt", "data": b64}]})
        req = urllib.request.Request(
            "http://127.0.0.1:%d/api/library/docs?limit=3&full=1" % self.port,
            headers={"X-Anlangen-Admin": "upload-test-token"})
        with urllib.request.urlopen(req, timeout=10) as r:
            got = json.loads(r.read().decode())
        self.assertTrue(any("Registro 90 dias" in (d.get("text") or "") for d in got["docs"]))


if __name__ == "__main__":
    unittest.main()
