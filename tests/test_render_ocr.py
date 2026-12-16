"""渲染层与扫描件 OCR 的单元测试（不联网、不依赖本机真浏览器 / 真 OCR 程序）。"""

import os
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from anlangen import docparse, ocr, render
from anlangen.engine import Engine
from anlangen.models import Source
from anlangen.store import Store


class TestRender(unittest.TestCase):
    def test_disabled_by_env(self):
        with mock.patch.dict(os.environ, {"ANLANGEN_RENDER": "0"}):
            r = render.render_html("https://example.com")
        self.assertFalse(r["ok"])
        self.assertIn("关闭", r["reason"])

    def test_find_browser_missing(self):
        with mock.patch.dict(os.environ, {"ANLANGEN_BROWSER": ""}), \
             mock.patch("anlangen.render.shutil.which", return_value=None), \
             mock.patch("anlangen.render.os.path.isfile", return_value=False):
            b = render.find_browser()
        self.assertFalse(b["ok"])
        self.assertIn("Chrome", b["reason"])

    def test_find_browser_env_path(self):
        tmp = tempfile.NamedTemporaryFile(delete=False)
        tmp.close()
        try:
            with mock.patch.dict(os.environ, {"ANLANGEN_BROWSER": tmp.name}):
                b = render.find_browser()
            self.assertTrue(b["ok"])
            self.assertEqual(b["reason"], "ANLANGEN_BROWSER")
        finally:
            os.unlink(tmp.name)

    def test_render_ok_with_fake_browser(self):
        fake = mock.Mock(stdout=b"<html><body><div id=app>ok</div></body></html>",
                         stderr=b"", returncode=0)
        with mock.patch("anlangen.render.find_browser",
                        return_value={"ok": True, "path": "chrome", "name": "chrome.exe"}), \
             mock.patch("anlangen.render.subprocess.run", return_value=fake) as run:
            r = render.render_html("https://example.com/list", timeout=5, budget_ms=1500)
        self.assertTrue(r["ok"])
        self.assertIn("id=app", r["html"])
        self.assertEqual(r["backend"], "chrome.exe")
        self.assertTrue(run.called)
        args = run.call_args[0][0]
        self.assertIn("--headless=new", args)
        self.assertIn("--virtual-time-budget=1500", args)

    def test_render_timeout(self):
        with mock.patch("anlangen.render.find_browser",
                        return_value={"ok": True, "path": "chrome", "name": "chrome"}), \
             mock.patch("anlangen.render.subprocess.run",
                        side_effect=render.subprocess.TimeoutExpired("chrome", 1)):
            r = render.render_html("https://example.com", timeout=1)
        self.assertFalse(r["ok"])
        self.assertIn("超时", r["reason"])

    def test_render_empty_output(self):
        fake = mock.Mock(stdout=b"", stderr=b"crashed", returncode=1)
        with mock.patch("anlangen.render.find_browser",
                        return_value={"ok": True, "path": "chrome", "name": "chrome"}), \
             mock.patch("anlangen.render.subprocess.run", return_value=fake):
            r = render.render_html("https://example.com")
        self.assertFalse(r["ok"])
        self.assertIn("未返回 DOM", r["reason"])

    def test_render_rejects_non_http(self):
        with mock.patch("anlangen.render.find_browser",
                        return_value={"ok": True, "path": "chrome", "name": "chrome"}):
            r = render.render_html("file:///etc/passwd")
        self.assertFalse(r["ok"])
        self.assertIn("http/https", r["reason"])


class TestRenderEngine(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mktemp()
        self.store = Store(path=self.tmp, audit_path=self.tmp + ".audit")
        self.engine = Engine(store=self.store)

    def tearDown(self):
        try:
            self.store.close()
        except Exception:
            pass
        for p in (self.tmp, self.tmp + ".audit", self.tmp + "-wal", self.tmp + "-shm"):
            if os.path.exists(p):
                try:
                    os.remove(p)
                except OSError:
                    pass

    def test_add_source_render_enabled_when_browser_available(self):
        src = Source(url="https://spa.example.com/list")
        with mock.patch("anlangen.probe.probe",
                        return_value={"orientation": "render", "ok": True, "evidence": "疑似 JS 渲染"}), \
             mock.patch("anlangen.render.available", return_value=True):
            r = self.engine.add_source(src)
        self.assertTrue(src.enabled)
        self.assertEqual(r["note"], "")

    def test_add_source_render_disabled_without_browser(self):
        src = Source(url="https://spa.example.com/list")
        with mock.patch("anlangen.probe.probe",
                        return_value={"orientation": "render", "ok": True, "evidence": "疑似 JS 渲染"}), \
             mock.patch("anlangen.render.available", return_value=False):
            r = self.engine.add_source(src)
        self.assertFalse(src.enabled)
        self.assertIn("渲染层不可用", r["note"])

    def test_process_render_page_extracts(self):
        src = Source(url="https://spa.example.com/intern")
        src.orientation = "render"
        src.enabled = True
        html = ("<html><head><title>2026 暑期实习生招聘</title></head><body>"
                "<article><h1>数据分析实习生</h1>"
                "<p>截止日期：2026-12-31。工作地点：上海。要求熟悉 Excel，实习期三个月。</p>"
                "</article></body></html>")
        with mock.patch("anlangen.compliance.check") as cp, \
             mock.patch("anlangen.render.render_html",
                        return_value={"ok": True, "html": html, "backend": "chrome",
                                      "bytes": len(html), "reason": "ok"}):
            cp.return_value.allowed = True
            cp.return_value.to_dict.return_value = {"allowed": True, "reason": "robots ok"}
            tpl = self.engine.suggest_template()
            tpl.keywords = ["实习"]
            got = self.engine._process_one(src, tpl, ["实习"], 30)
        self.assertIsNotNone(got)
        intel, _ = got
        self.assertTrue(intel.title or intel.highlights)
        self.assertIn("实习", intel.title + " ".join(intel.highlights))

    def test_process_render_fail_returns_none(self):
        src = Source(url="https://spa.example.com/x")
        src.orientation = "render"
        src.enabled = True
        with mock.patch("anlangen.compliance.check") as cp, \
             mock.patch("anlangen.render.render_html",
                        return_value={"ok": False, "html": "", "backend": "",
                                      "bytes": 0, "reason": "未找到浏览器"}):
            cp.return_value.allowed = True
            cp.return_value.to_dict.return_value = {"allowed": True, "reason": "ok"}
            tpl = self.engine.suggest_template()
            self.assertIsNone(self.engine._process_one(src, tpl, ["实习"], 30))


class TestOcr(unittest.TestCase):
    def test_available_empty(self):
        with mock.patch.dict(sys.modules, {"rapidocr_onnxruntime": None}), \
             mock.patch("anlangen.ocr.shutil.which", return_value=None):
            a = ocr.available()
        self.assertFalse(a["ok"])
        self.assertEqual(a["backends"], [])
        self.assertIn("OCR 后端", a["reason"])

    def test_available_with_tesseract(self):
        with mock.patch.dict(sys.modules, {"rapidocr_onnxruntime": None}), \
             mock.patch("anlangen.ocr.shutil.which", return_value="/usr/bin/tesseract"):
            a = ocr.available()
        self.assertTrue(a["ok"])
        self.assertEqual(a["backends"], ["tesseract"])

    def test_tesseract_ocr(self):
        fake = mock.Mock(stdout=b"INVOICE NO. A-1024\nAMOUNT USD 1,000.00\n",
                         stderr=b"", returncode=0)
        with mock.patch.dict(sys.modules, {"rapidocr_onnxruntime": None}), \
             mock.patch("anlangen.ocr._find_tesseract", return_value="/usr/bin/tesseract"), \
             mock.patch("anlangen.ocr.subprocess.run", return_value=fake):
            r = ocr.ocr_image(b"\x89PNG\r\n\x1a\n" + b"0" * 20)
        self.assertTrue(r["ok"])
        self.assertEqual(r["backend"], "tesseract")
        self.assertIn("INVOICE NO. A-1024", r["text"])

    def test_no_backend_reason(self):
        with mock.patch.dict(sys.modules, {"rapidocr_onnxruntime": None}), \
             mock.patch("anlangen.ocr._find_tesseract", return_value=""):
            r = ocr.ocr_image(b"\x89PNG\r\n\x1a\n" + b"0" * 20)
        self.assertFalse(r["ok"])
        self.assertIn("OCR 后端", r["reason"])

    def test_pdf_without_pdfium(self):
        with mock.patch("anlangen.ocr.available",
                        return_value={"ok": True, "backends": ["tesseract"], "pdf": False}), \
             mock.patch("anlangen.ocr._has_pdfium", return_value=False):
            r = ocr.ocr_pdf(b"%PDF-1.4")
        self.assertFalse(r["ok"])
        self.assertIn("pypdfium2", r["reason"])


class TestDocparseOcr(unittest.TestCase):
    def test_png_uses_ocr(self):
        with mock.patch("anlangen.ocr.ocr_image",
                        return_value={"ok": True, "text": "采购单位：吉林大学\n预算：250 万元",
                                      "backend": "tesseract", "chars": 20, "reason": ""}):
            doc, why = docparse.parse_bytes("scan.png", b"\x89PNG\r\n\x1a\n" + b"0" * 16)
        self.assertIsNotNone(doc, why)
        self.assertIn("吉林大学", doc["text"])
        self.assertEqual(doc["ocr"]["backend"], "tesseract")

    def test_png_ocr_unavailable(self):
        with mock.patch("anlangen.ocr.ocr_image",
                        return_value={"ok": False, "text": "", "backend": "", "chars": 0,
                                      "reason": "没有 OCR 后端"}):
            doc, why = docparse.parse_bytes("scan.jpg", b"\xff\xd8\xff" + b"0" * 16)
        self.assertIsNone(doc)
        self.assertIn("OCR", why)

    def test_scanned_pdf_falls_back_to_ocr(self):
        with mock.patch("anlangen.docparse._pdf_text", return_value=""), \
             mock.patch("anlangen.ocr.ocr_pdf",
                        return_value={"ok": True, "text": "信用证号 574LC1100896",
                                      "backend": "tesseract", "pages": 1, "chars": 15}):
            doc, why = docparse.parse_bytes("scan.pdf", b"%PDF-1.4 fake")
        self.assertIsNotNone(doc, why)
        self.assertIn("574LC1100896", doc["text"])
        self.assertEqual(doc["ocr"]["pages"], 1)

    def test_scanned_pdf_ocr_missing_gives_reason(self):
        with mock.patch("anlangen.docparse._pdf_text", return_value=""), \
             mock.patch("anlangen.ocr.ocr_pdf",
                        return_value={"ok": False, "text": "", "reason": "需先装 pypdfium2"}):
            doc, why = docparse.parse_bytes("scan.pdf", b"%PDF-1.4 fake")
        self.assertIsNone(doc)
        self.assertIn("pypdfium2", why)

    def test_normal_pdf_not_ocr(self):
        with mock.patch("anlangen.docparse._pdf_text", return_value="这是一份有文字层的正常 PDF 正文内容。"), \
             mock.patch("anlangen.ocr.ocr_pdf") as m:
            doc, why = docparse.parse_bytes("normal.pdf", b"%PDF-1.4 fake")
        self.assertIsNotNone(doc)
        self.assertNotIn("ocr", doc)
        m.assert_not_called()


if __name__ == "__main__":
    unittest.main()
