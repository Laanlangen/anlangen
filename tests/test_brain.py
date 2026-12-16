"""企业规则大脑（一期）测试。夹具全部是公开可查的真实文件（examples/real/）。"""
from __future__ import annotations

import json
import os
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from anlangen.brain import rules, store as bstore  # noqa: E402

REAL = os.path.join(ROOT, "examples", "real")
sys.argv = [sys.argv[0]]

import server  # noqa: E402
from anlangen.store import Store  # noqa: E402
from http.server import ThreadingHTTPServer  # noqa: E402


def _text(name: str) -> str:
    with open(os.path.join(REAL, name), encoding="utf-8") as f:
        return f.read()


class TestRulesOnRealDocs(unittest.TestCase):
    def _check_spans(self, text, res):
        for h in res["fields"]:
            self.assertEqual(text[h["start"]:h["end"]], h["value"], h["rule_id"])

    def test_customs_notice(self):
        t = _text("customs_2025_58.txt")
        r = rules.extract(t)
        self.assertFalse(r["uses_llm"])
        self.assertEqual(r["egress"], "none")
        by = {h["field"]: h for h in r["fields"]}
        self._check_spans(t, r)
        self.assertEqual(by["doc_no"]["norm"], "2025年第58号")
        self.assertEqual(by["doc_no"]["status"], "auto")
        self.assertEqual(by["issuer"]["value"], "中华人民共和国海关总署")
        self.assertEqual(by["sign_org"]["value"], "海关总署")
        self.assertEqual(by["sign_date"]["norm"], "2025-04-09")
        self.assertEqual(by["sign_date"]["status"], "auto")
        self.assertEqual(by["effective_time"]["norm"], "2025-04-10 12:01")
        self.assertEqual(by["effective_time"]["status"], "review")
        self.assertEqual(r["conflicts"], [])

    def test_sse_listed_company_announcement(self):
        t = _text("sse_688621_20251212.txt")
        r = rules.extract(t)
        by = {h["field"]: h for h in r["fields"]}
        self._check_spans(t, r)
        self.assertEqual(by["stock_code"]["value"], "688621")
        self.assertEqual(by["stock_abbr"]["value"], "阳光诺和")
        self.assertEqual(by["doc_no"]["norm"], "2025-108")
        self.assertEqual(by["issuer"]["value"], "北京阳光诺和药物研究股份有限公司")
        self.assertEqual(by["sign_org"]["value"], "北京阳光诺和药物研究股份有限公司董事会")
        self.assertEqual(by["sign_date"]["norm"], "2025-12-12")
        self.assertEqual(by["investment_amount"]["value"], "2,000 万元")
        self.assertEqual(by["investment_amount"]["norm"], "20000000 元")
        self.assertEqual(by["investment_amount"]["status"], "review")

    def test_ccgp_tender_notice(self):
        t = _text("ccgp_t20251120_25734773.txt")
        r = rules.extract(t)
        by = {h["field"]: h for h in r["fields"]}
        self._check_spans(t, r)
        self.assertEqual(by["project_no"]["value"], "ZZGJ20250268")
        self.assertEqual(by["budget"]["norm"], "9882000 元")
        self.assertEqual(by["budget"]["status"], "auto")
        self.assertEqual(by["price_cap"]["norm"], "9882000 元")
        self.assertEqual(by["deadline"]["norm"], "2025-12-11 09:30")
        self.assertEqual(by["deadline"]["status"], "auto")
        self.assertEqual(by["publish_time"]["norm"], "2025-11-20 16:26")
        self.assertEqual(by["buyer"]["value"], "财政部信息网络中心")
        self.assertEqual(by["buyer"]["status"], "review")
        self.assertNotIn("\n", by["deadline"]["value"])
        self.assertNotIn("\n", by["publish_time"]["value"])

    def test_conflict_goes_to_review(self):
        t = "截止时间：2025年12月11日 09点30分\n补充说明：截止时间：2025年12月12日 17点00分\n"
        r = rules.extract(t)
        self.assertEqual(len(r["conflicts"]), 1)
        dl = [h for h in r["fields"] if h["field"] == "deadline"]
        self.assertEqual(len(dl), 2)
        self.assertTrue(all(h["status"] == "review" for h in dl))

    def test_rules_module_has_no_network_or_llm(self):
        with open(os.path.join(ROOT, "anlangen", "brain", "rules.py"), encoding="utf-8") as f:
            src = f.read()
        for bad in ("import urllib", "import socket", "import requests", "from .. import llm",
                    "import llm"):
            self.assertNotIn(bad, src)


class TestBrainStore(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self._old = os.environ.get("ANLANGEN_BRAIN_DIR")
        os.environ["ANLANGEN_BRAIN_DIR"] = self.tmp
        self.text = _text("customs_2025_58.txt")

    def tearDown(self):
        if self._old is None:
            os.environ.pop("ANLANGEN_BRAIN_DIR", None)
        else:
            os.environ["ANLANGEN_BRAIN_DIR"] = self._old

    def test_save_review_and_reuse(self):
        got = bstore.extract_doc("ACME", self.text, title="海关公告")
        self.assertTrue(got["ok"])
        self.assertFalse(got["reused"])
        self.assertEqual(got["stats"]["total"] + 0, 5)
        self.assertEqual(got["stats"]["auto"], 4)
        self.assertEqual(got["stats"]["review"], 1)
        fields = got["fields"]
        self.assertTrue(all(isinstance(f["start"], int) for f in fields))

        weak = [f for f in fields if f["status"] == "review"][0]
        rv = bstore.review("ACME", got["id"], weak["id"], "confirm", by_tid="tk1", by_label="张工")
        self.assertTrue(rv["ok"])
        self.assertEqual(rv["status"], "confirmed")
        self.assertTrue(rv["sample_saved"])

        other = [f for f in fields if f["field"] == "sign_org"][0]
        rv2 = bstore.review("ACME", got["id"], other["id"], "correct",
                            value="海关总署（修订）", by_tid="tk1")
        self.assertEqual(rv2["status"], "corrected")
        self.assertEqual(rv2["review_value"], "海关总署（修订）")
        bad = bstore.review("ACME", got["id"], other["id"], "correct", value="")
        self.assertFalse(bad["ok"])

        again = bstore.extract_doc("ACME", self.text)
        self.assertTrue(again["reused"])
        st = {f["id"]: f["status"] for f in again["fields"]}
        self.assertEqual(st[weak["id"]], "confirmed")
        self.assertEqual(st[other["id"]], "corrected")
        sm = bstore.summary("ACME")
        self.assertEqual(sm["samples"], 2)
        self.assertEqual(len(bstore.export_samples("ACME")["samples"]), 2)

    def test_implicit_events_and_signals(self):
        got = bstore.extract_doc("ORG-E", self.text)
        weak = [f for f in got["fields"] if f["status"] == "review"][0]
        self.assertFalse(bstore.record_event("ORG-E", got["id"], "fly")["ok"])
        r1 = bstore.record_event("ORG-E", got["id"], "view_source", extraction_id=weak["id"],
                                 field=weak["field"], by_tid="tk")
        r2 = bstore.record_event("ORG-E", got["id"], "confirm_layout", field=weak["field"])
        self.assertTrue(r1["ok"] and r2["ok"])
        self.assertEqual(r1["weight"], 0.4)
        self.assertEqual(r2["weight"], 0.3)
        sig = bstore.learning_signals("ORG-E", got["id"])["signals"]
        self.assertIn(weak["field"], sig)
        self.assertAlmostEqual(sig[weak["field"]]["implicit"], 0.7)
        self.assertEqual(sig[weak["field"]]["events"], {"view_source": 1, "confirm_layout": 1})
        self.assertEqual(bstore.summary("ORG-E")["events"], 2)

    def test_suggest_terms_finds_domain_words(self):
        ts = bstore.suggest_terms(self.text, 15)
        terms = [x["term"] for x in ts]
        self.assertIn("加工贸易", terms)
        for x in ts:
            self.assertEqual(self.text[x["start"]:x["end"]], x["term"])
        t2 = _text("ccgp_t20251120_25734773.txt")
        terms2 = [x["term"] for x in bstore.suggest_terms(t2, 15)]
        self.assertIn("招标文件", terms2)

    def test_tenant_isolation(self):
        a = bstore.extract_doc("ORG-A", self.text)
        b = bstore.extract_doc("ORG-B", self.text)
        self.assertNotEqual(bstore.org_path("ORG-A"), bstore.org_path("ORG-B"))
        # A 的复核只落在 A 的库：B 同一份正文的同一字段仍是待核、B 的样本数仍为 0
        weak_a = [f for f in a["fields"] if f["status"] == "review"][0]
        self.assertTrue(bstore.review("ORG-A", a["id"], weak_a["id"], "confirm")["ok"])
        weak_b = [f for f in b["fields"] if f["status"] == "review"][0]
        self.assertEqual(weak_b["id"], weak_a["id"])   # 两个库各自自增，编号会撞
        doc_b = bstore.get_doc("ORG-B", b["id"])
        self.assertEqual([f for f in doc_b["fields"] if f["id"] == weak_b["id"]][0]["status"],
                         "review")
        self.assertEqual(bstore.summary("ORG-B")["samples"], 0)
        self.assertEqual(bstore.summary("ORG-A")["samples"], 1)
        # 不存在的 doc id / extraction id 一律拒绝
        self.assertFalse(bstore.get_doc("ORG-B", 99999).get("ok"))
        self.assertFalse(bstore.review("ORG-B", b["id"], 9999, "confirm")["ok"])


class TestBrainHTTP(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.dir = tempfile.mkdtemp()
        cls._old_brain = os.environ.get("ANLANGEN_BRAIN_DIR")
        os.environ["ANLANGEN_BRAIN_DIR"] = os.path.join(cls.dir, "brain")
        cls.saved_store = server.store
        server.store = Store(os.path.join(cls.dir, "t.db"))
        cls.srv = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        cls.port = cls.srv.server_address[1]
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()
        cls._old_env = os.environ.get("ANLANGEN_ADMIN_TOKEN")
        os.environ["ANLANGEN_ADMIN_TOKEN"] = "brain-test-token"
        server._admin_token_cache.clear()

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()
        server.store.close()
        server.store = cls.saved_store
        if cls._old_brain is None:
            os.environ.pop("ANLANGEN_BRAIN_DIR", None)
        else:
            os.environ["ANLANGEN_BRAIN_DIR"] = cls._old_brain
        if cls._old_env is None:
            os.environ.pop("ANLANGEN_ADMIN_TOKEN", None)
        else:
            os.environ["ANLANGEN_ADMIN_TOKEN"] = cls._old_env
        server._admin_token_cache.clear()

    def _req(self, method, path, obj=None, token="brain-test-token"):
        data = json.dumps(obj).encode() if obj is not None else None
        req = urllib.request.Request("http://127.0.0.1:%d%s" % (self.port, path),
                                     data=data, method=method,
                                     headers={"Content-Type": "application/json",
                                              "X-Anlangen-Admin": token or ""})
        try:
            with urllib.request.urlopen(req, timeout=10) as r:
                return r.status, json.loads(r.read().decode())
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read().decode() or "{}")

    def test_extract_doc_review_flow(self):
        st, _ = self._req("POST", "/api/brain/extract", {"text": "x"}, token="bad")
        self.assertEqual(st, 403)
        text = _text("ccgp_t20251120_25734773.txt")
        st, got = self._req("POST", "/api/brain/extract",
                            {"text": text, "title": "政采招标公告"})
        self.assertEqual(st, 200, got)
        self.assertTrue(got["ok"])
        self.assertFalse(got["uses_llm"])
        # rules 6 条自动 + trade 新增命中「合同履行期限：项目建设工期为15个月」1 条自动
        self.assertEqual(got["stats"]["auto"], 7)
        weak = [f for f in got["fields"] if f["status"] == "review"][0]
        st, rv = self._req("POST", "/api/brain/review",
                           {"doc_id": got["id"], "id": weak["id"], "action": "confirm"})
        self.assertEqual(st, 200, rv)
        self.assertEqual(rv["status"], "confirmed")
        st, doc = self._req("GET", "/api/brain/doc?id=%d" % got["id"])
        self.assertEqual(st, 200)
        self.assertEqual(doc["stats"]["confirmed"], 1)
        st, lst = self._req("GET", "/api/brain/docs")
        self.assertEqual(st, 200)
        self.assertEqual(lst["summary"]["samples"], 1)
        # 隐式反馈 / 信号 / 领域词候选
        st, ev = self._req("POST", "/api/brain/event",
                           {"doc_id": got["id"], "id": weak["id"],
                            "event": "view_source", "field": weak["field"]})
        self.assertEqual(st, 200, ev)
        st, sg = self._req("GET", "/api/brain/signals?doc_id=%d" % got["id"])
        self.assertEqual(st, 200)
        self.assertEqual(sg["signals"][weak["field"]]["events"].get("view_source"), 1)
        st, sug = self._req("GET", "/api/brain/suggest?id=%d" % got["id"])
        self.assertEqual(st, 200)
        self.assertTrue(any(x["term"] for x in sug["terms"]))
        # POST 路由不能落到 do_GET：GET 调用 /api/brain/extract 应是 404/405 而不是被执行
        st_get, _ = self._req("GET", "/api/brain/extract")
        self.assertNotEqual(st_get, 200)


if __name__ == "__main__":
    unittest.main(verbosity=2)
