"""单元测试：标准库 unittest，无需 pytest。运行：python -m unittest discover -s tests -v"""

import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from anlangen.engine import Engine
from anlangen.models import Source, Template, Article
from anlangen.store import Store
from anlangen import extract, timefilter, distill
from anlangen.pro import QualityScorer, AlertEngine, AlertRule, ProfileEvolution, KeywordBorrow


class TempStoreMixin:
    def setUp(self):
        self.tmp = tempfile.mktemp()
        self.store = Store(path=self.tmp, audit_path=self.tmp + ".audit")

    def tearDown(self):
        # SQLite 连接未关闭时 Windows 会锁住 db 文件，必须先 close 再删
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


class TestExtraction(TempStoreMixin, unittest.TestCase):
    def test_extract_title_and_body(self):
        from anlangen.demo_data import DEMO_PAGES
        page = DEMO_PAGES["https://example.edu.cn/jobs"]
        art = extract.extract(page["html"], "https://example.edu.cn/jobs",
                              page["headers"], keywords=["实习"])
        self.assertIn("金融分析师实习生", art.title)
        self.assertIn("截止", art.body)
        self.assertEqual(art.publish_time, "2026-12-09")
        self.assertEqual(art.time_source, "jsonld")
        self.assertIn("实习", art.keywords_hit)

    def test_noise_removed(self):
        from anlangen.demo_data import DEMO_PAGES
        page = DEMO_PAGES["https://example.edu.cn/jobs"]
        art = extract.extract(page["html"], "x")
        self.assertNotIn("友情链接", art.body)


class TestTimeFilter(unittest.TestCase):
    def test_half_life(self):
        self.assertAlmostEqual(timefilter.decay_score(7, 7), 0.5, places=3)
        self.assertAlmostEqual(timefilter.decay_score(30, 30), 0.5, places=3)

    def test_in_window(self):
        art = Article(title="t", body="b", url="u",
                      publish_time="2026-12-09", time_source="jsonld")
        inwin, trusted = timefilter.in_window(art, 30)
        self.assertTrue(inwin)
        self.assertTrue(trusted)

    def test_review_dates(self):
        dates = timefilter.review_dates("2026-12-01")
        self.assertEqual(len(dates), 4)  # 1/3/7/30


class TestEngine(TempStoreMixin, unittest.TestCase):
    def test_offline_full_chain(self):
        e = Engine(store=self.store, offline=True)
        for url in ["https://example.edu.cn/jobs", "https://example.gov.cn/policy",
                    "https://example-bid.cn/tender"]:
            info = e.add_source(Source(url=url))
            self.assertEqual(info["orientation"], "offline")
        # 实习模板不该把关键词/字段都无命中的政策页推送出来
        r0 = e.run(days=30, template=Template.internship())
        self.assertEqual(len(r0["intel"]), 2)
        # 用覆盖三类页面的综合模板验证三源完整链路
        r = e.run(days=30, template=Template("综合", ["发布时间"], ["实习", "意见", "招标"]))
        self.assertEqual(len(r["intel"]), 3)
        self.assertIn("report", r)
        self.assertTrue(any("金融分析师实习生" in x["title"] for x in r["intel"]))

    def test_pro_layer(self):
        e = Engine(store=self.store, offline=True, use_pro=True)
        self.assertIsNotNone(e._pro)
        e.add_source(Source(url="https://example.edu.cn/jobs"))
        r = e.run(days=30)
        self.assertIsNotNone(r["pro_stats"])
        self.assertIn("quality_grades", r["pro_stats"])


class TestPro(unittest.TestCase):
    def test_quality_grade(self):
        q = QualityScorer()
        self.assertEqual(q.grade(0.9), "A-推送")
        self.assertEqual(q.grade(0.2), "D-丢弃")

    def test_alert_rule(self):
        rule = AlertRule(name="test", keywords=["截止"], min_quality=0.5, level="critical")
        intel = __import__("anlangen.models", fromlist=["Intel"]).Intel(
            title="t", url="u", source="校内", score=0.8, highlights=["网申截止日期"])
        self.assertTrue(rule.matches(intel, 0.8))
        self.assertFalse(rule.matches(intel, 0.3))

    def test_borrow_scope_guard(self):
        self.assertTrue(KeywordBorrow.scope_guard(["edu.cn"], "https://job.edu.cn/a"))
        self.assertFalse(KeywordBorrow.scope_guard(["edu.cn"], "https://evil.com/a"))

    def test_evolution_decay(self):
        ev = ProfileEvolution()
        ev.observe("实习", "accept")
        self.assertGreater(ev._weights["实习"], 0.5)


if __name__ == "__main__":
    unittest.main()
