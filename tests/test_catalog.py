"""分类目录：领域名不该写死在代码里，任何词也不该补出空词表。"""

import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from anlangen import catalog                    # noqa: E402
from anlangen.pro import KeywordBorrow          # noqa: E402


class CatalogTest(unittest.TestCase):
    def test_seed_has_categories(self):
        cats = catalog.load()
        self.assertGreaterEqual(len(cats), 12)
        self.assertIn("考研", [c["name"] for c in cats])
        # 每条都得有字段和词，否则模板是空壳
        for c in cats:
            self.assertTrue(c["fields"], c["name"])
            self.assertGreaterEqual(len(c["keywords"]), 8, c["name"])

    def test_match_longest_and_alias(self):
        self.assertEqual(catalog.match("考研报名时间")["name"], "考研")
        self.assertEqual(catalog.match("我想做跨境出口")["name"], "外贸")
        self.assertEqual(catalog.match("研究生考试国家线")["name"], "考研")
        self.assertIsNone(catalog.match("火星移民"))

    def test_expand_never_empty(self):
        for text in ("考研", "商机", "火星移民", "我想找浙江的国土空间规划实习，最好有截止时间"):
            got = catalog.expand(text)
            self.assertTrue(got["keywords"], text)
            self.assertLessEqual(len(got["keywords"]), 12)
        # 不在旧词表里的词必须有词面兜底，而不是只给「通知/公告」
        got = catalog.expand("考研")
        self.assertEqual(got["category"], "考研")
        self.assertEqual(got["source"], "dict")
        self.assertIn("国家线", got["keywords"])
        got = catalog.expand("火星移民")
        self.assertEqual(got["source"], "split")
        self.assertIn("火星移民", got["keywords"])

    def test_borrow_reports_source(self):
        kb = KeywordBorrow()
        kws = kb.expand("考研什么时候报名")
        self.assertEqual(kb.source, "dict")
        self.assertEqual(kb.category, "考研")
        self.assertGreaterEqual(len(kws), 10)
        kb2 = KeywordBorrow()
        self.assertTrue(kb2.expand("火星移民"))
        self.assertEqual(kb2.source, "split")

    def test_csv_import_merges_by_name(self):
        tmp = tempfile.mkdtemp()
        path = os.path.join(tmp, "cats.json")
        csv_path = os.path.join(tmp, "in.csv")
        with open(csv_path, "w", encoding="utf-8") as f:
            f.write("分类,别名,字段模板,初始关键词\n"
                    "考研,研究生考试,分数线|调剂,考研|国家线|调剂|复试\n"
                    "碳关税,CBAM,税则|申报,碳关税|CBAM|欧盟|报关|碳足迹\n")
        rows = catalog.read_table(csv_path)
        self.assertEqual([r["name"] for r in rows], ["考研", "碳关税"])
        catalog.save(catalog.merge(catalog.load(), rows), path)
        cats = catalog.load(path)
        names = [c["name"] for c in cats]
        self.assertEqual(len(names), len(set(names)))       # 不重复
        self.assertIn("碳关税", names)
        ky = [c for c in cats if c["name"] == "考研"][0]
        self.assertEqual(ky["keywords"][:2], ["考研", "国家线"])   # 新表覆盖旧表


if __name__ == "__main__":
    unittest.main()
