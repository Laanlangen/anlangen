"""本地化质检接入测试：术语库按客户隔离、检查规则、翻译记忆与失败路径（不联网）。"""
import base64
import os
import tempfile
import unittest
from unittest import mock

from anlangen import lqa_bridge


class LqaIntegrationTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self._old = os.environ.get("ANLANGEN_DATA_DIR")
        os.environ["ANLANGEN_DATA_DIR"] = self.tmp.name

    def tearDown(self):
        if self._old is None:
            os.environ.pop("ANLANGEN_DATA_DIR", None)
        else:
            os.environ["ANLANGEN_DATA_DIR"] = self._old
        self.tmp.cleanup()

    def test_terms_import_and_client_isolation(self):
        r = lqa_bridge.import_terms_csv(
            "原文,译文,备注,禁用译法,歧义\ncomprimidos,片剂,剂型,,0\n"
            "INMETRO,巴西国家计量质量和技术研究院,,巴西计量院|INMETRO 认证,0\n",
            client="ACME", group="医疗器械")
        self.assertTrue(r["ok"])
        self.assertEqual(r["imported"], 2)
        # ACME 命中术语
        got = lqa_bridge.check({"src": "A embalagem contém 90 comprimidos.",
                                "tgt": "包装内含 90 片。", "client": "ACME"})
        rules = [x["rule"] for x in got["findings"]]
        self.assertIn("glossary", rules)
        # 别的客户不能用 ACME 的条目
        got2 = lqa_bridge.check({"src": "A embalagem contém 90 comprimidos.",
                                 "tgt": "包装内含 90 片。", "client": "OTHER"})
        self.assertNotIn("glossary", [x["rule"] for x in got2["findings"]])
        # 禁用译法报错
        got3 = lqa_bridge.check({"src": "Certificado INMETRO válido.",
                                 "tgt": "INMETRO 认证有效。", "client": "ACME"})
        fs = [x for x in got3["findings"] if x["rule"] == "term_forbidden"]
        self.assertTrue(fs)
        self.assertEqual(fs[0]["severity"], "error")

    def test_check_rules_and_extra_terms(self):
        got = lqa_bridge.check({
            "src": "Total {{amount}} USD 90\n\nManter em local seco.",
            "tgt": "总计 900 美元\n\nManter em local seco.",
            "glossary": "comprimidos=>片剂"})
        self.assertTrue(got["ok"])
        rules = {x["rule"] for x in got["findings"]}
        self.assertIn("placeholder", rules)
        self.assertIn("number", rules)
        empty = lqa_bridge.check({"src": "só texto", "tgt": ""})
        self.assertFalse(empty["ok"])
        self.assertIn("译文", empty["error"])
        miss = lqa_bridge.check({"src": "ok", "tgt": "", "allow_empty_tgt": True})
        self.assertTrue(miss["ok"])
        self.assertIn("misalign", [x["rule"] for x in miss["findings"]])

    def test_translate_tm_exact_and_number_change(self):
        calls = []

        def fake_chat(prompt, system="", timeout=30.0, max_tokens=1500, override=None):
            calls.append(1)
            seg = prompt.split("待译段落：\n", 1)[-1]
            return {"ok": True, "text": "[译]" + seg, "model": "mock", "provider": "mock",
                    "elapsed_ms": 1, "usage": {"total_tokens": 10}}

        with mock.patch("anlangen.llm.chat_ex", side_effect=fake_chat):
            src = "Parágrafo um com 90 comprimidos.\n\nParágrafo dois estável."
            r1 = lqa_bridge.translate({"src": src, "tgt_lang": "zh", "client": "ACME"})
            self.assertTrue(r1["ok"])
            self.assertEqual(r1["calls"], 2)
            self.assertEqual(r1["tm"]["tm_miss"], 2)
            r2 = lqa_bridge.translate({"src": src, "tgt_lang": "zh", "client": "ACME"})
            self.assertTrue(r2["ok"])
            self.assertEqual(r2["calls"], 0)
            self.assertEqual(r2["tm"]["tm_exact"], 2)
            # 数字改了：该段绝不能用旧记忆，其余段照常命中
            src2 = "Parágrafo um com 120 comprimidos.\n\nParágrafo dois estável."
            r3 = lqa_bridge.translate({"src": src2, "tgt_lang": "zh", "client": "ACME"})
            self.assertTrue(r3["ok"])
            self.assertEqual(r3["calls"], 1)
            self.assertEqual(r3["tm"]["tm_exact"], 1)
            self.assertEqual(r3["tm"]["tm_miss"], 1)

    def test_translate_without_model_fails_honestly(self):
        with mock.patch("anlangen.llm.chat_ex",
                        return_value={"ok": False, "error": "no_key"}):
            r = lqa_bridge.translate({"src": "texto", "tgt_lang": "zh"})
        self.assertFalse(r["ok"])
        self.assertIn("no_key", r["error"])
        self.assertNotIn("text", r)

    def test_parse_document_and_meta(self):
        data = base64.b64encode("Linha um.\n\nLinha dois.".encode("utf-8")).decode()
        r = lqa_bridge.parse_document("a.txt", data)
        self.assertTrue(r["ok"])
        self.assertIn("Linha dois", r["text"])
        m = lqa_bridge.meta()
        self.assertTrue(m["ok"])
        self.assertIn("docx", m["parsers"])


if __name__ == "__main__":
    unittest.main()
