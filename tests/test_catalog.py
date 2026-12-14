"""分类目录：领域名不该写死在代码里，任何词也不该补出空词表。"""

import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from anlangen import catalog                    # noqa: E402
from anlangen.pro import KeywordBorrow          # noqa: E402


class CatalogTest(unittest.TestCase):
    """这些用例锁的是出货样例（seed）：现场 data/categories.json 可以被用户整表替换，
    测试不能跟着变，否则「树结构对不对」就没人守了。"""

    def setUp(self):
        self._old = os.environ.get("ANLANGEN_CATEGORIES")
        os.environ["ANLANGEN_CATEGORIES"] = catalog.SEED_FILE

    def tearDown(self):
        if self._old is None:
            os.environ.pop("ANLANGEN_CATEGORIES", None)
        else:
            os.environ["ANLANGEN_CATEGORIES"] = self._old

    def test_seed_is_a_tree(self):
        cats = catalog.load()
        self.assertGreaterEqual(len(cats), 240)                # 板块+类别+环节
        self.assertEqual(len(catalog.tree()), 8)                # A–H 八个板块
        # 叶子必须有字段和词，否则选下去是空模板；板块/类别可以只用来收窄
        for c in catalog.leaves():
            self.assertTrue(c["fields"], c["name"])
            self.assertGreaterEqual(len(c["keywords"]), 1, c["name"])
        deep = [c for c in cats if c["depth"] >= 2]
        self.assertGreaterEqual(len(deep), 150)                 # 环节这一层
        for c in deep:
            self.assertEqual(c["id"], "/".join(c["path"]))
            self.assertEqual(c["parent_id"], "/".join(c["path"][:-1]))
        # 同名不同枝能共存（每个类别下都有「岗位 / 环节 / 单据」这类节点）
        ids = [c["id"] for c in cats if c["name"] == "岗位"]
        self.assertGreaterEqual(len(ids), 3)
        self.assertEqual(len(ids), len(set(ids)))

    def test_match_longest_and_alias(self):
        # 词条与口语别名都要能定位：整词命中往上游走，细词命中落到具体那一节
        self.assertEqual(catalog.match("考研")["name"], "A2 研究生入学考试")
        self.assertEqual(catalog.match("国家线")["name"], "分数线")
        self.assertIsNone(catalog.match("火星移民"))

    def test_parent_expand_merges_children(self):
        # 板块/类别本身没有词表，点它要并下级词
        got = catalog.expand("考研")
        self.assertEqual(got["source"], "dict")
        self.assertGreaterEqual(len(got["keywords"]), 8)
        self.assertIn("初试", got["keywords"])
        self.assertIn("国家线", got["keywords"])          # 「考研」不该只给考试环节
        # 并下级时不要把子类名当检索词（「A2 研究生入学考试」这种词搜不出东西）
        self.assertFalse([k for k in got["keywords"] if k[:1].isalpha() and " " in k[:4]])

    def test_expand_never_empty(self):
        for text in ("考研", "补贴", "火星移民", "我想找浙江的国土空间规划实习，最好有截止时间"):
            got = catalog.expand(text)
            self.assertTrue(got["keywords"], text)
            self.assertLessEqual(len(got["keywords"]), 12)
        got = catalog.expand("火星移民")
        self.assertEqual(got["source"], "split")
        self.assertIn("火星移民", got["keywords"])

    def test_borrow_reports_source(self):
        kb = KeywordBorrow()
        kws = kb.expand("考研什么时候报名")
        self.assertEqual(kb.source, "dict")
        self.assertTrue(kb.category)
        self.assertGreaterEqual(len(kws), 4)
        kb2 = KeywordBorrow()
        self.assertTrue(kb2.expand("火星移民"))
        self.assertEqual(kb2.source, "split")

    def test_csv_import_merges_by_name(self):
        tmp = tempfile.mkdtemp()
        path = os.path.join(tmp, "cats.json")
        csv_path = os.path.join(tmp, "in.csv")
        with open(csv_path, "w", encoding="utf-8") as f:
            f.write("分类路径,分类,别名,字段模板,初始关键词\n"
                    "升学/考研,考研,研究生考试,分数线|调剂,考研|国家线|调剂|复试\n"
                    "贸易/外贸/碳关税,碳关税,CBAM,税则|申报,碳关税|CBAM|欧盟|报关|碳足迹\n")
        rows = catalog.read_table(csv_path)
        ids = [r["id"] for r in rows]
        self.assertIn("升学/考研", ids)
        self.assertIn("贸易/外贸/碳关税", ids)
        self.assertIn("贸易/外贸", ids)          # 中间层自动补
        catalog.save(catalog.merge(catalog.load(), rows), path)
        cats = catalog.load(path)
        ids = [c["id"] for c in cats]
        self.assertEqual(len(ids), len(set(ids)))           # id（路径）唯一
        names = [c["name"] for c in cats]
        self.assertIn("碳关税", names)
        self.assertIn("贸易/外贸", [c["id"] for c in cats])      # 中间层自动补出来
        ky = [c for c in cats if c["id"] == "升学/考研"][0]
        self.assertTrue(ky["path"] == ["升学", "考研"])           # 路径就是树
        self.assertEqual(ky["keywords"][:2], ["考研", "国家线"])


class TermLibraryTest(unittest.TestCase):
    """用户给的职业赛道词条库（569 条词条）：导入后必须是三级树、叶子有词有字段。"""

    CSV = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                       "docs", "categories-职业赛道岗位词条库.csv")

    def setUp(self):
        if not os.path.exists(self.CSV):
            self.skipTest("词条库表不在")
        self.tmp = os.path.join(tempfile.mkdtemp(), "cats.json")
        catalog.save(catalog.read_table(self.CSV), self.tmp)
        self._old = os.environ.get("ANLANGEN_CATEGORIES")
        os.environ["ANLANGEN_CATEGORIES"] = self.tmp

    def tearDown(self):
        if self._old is None:
            os.environ.pop("ANLANGEN_CATEGORIES", None)
        else:
            os.environ["ANLANGEN_CATEGORIES"] = self._old

    def test_three_levels_and_leaves_usable(self):
        roots = catalog.tree()
        self.assertGreaterEqual(len(roots), 6)                     # 板块
        cats = catalog.load()
        self.assertGreaterEqual(len(cats), 200)                    # 板块+类别+环节
        deep = [c for c in cats if c["depth"] >= 2]
        self.assertGreaterEqual(len(deep), 150)                    # 环节这一层
        for c in catalog.leaves():
            self.assertTrue(c["fields"], c["name"])                # 选下去不能是空模板
            self.assertTrue(c["keywords"], c["name"])

    def test_terms_are_searchable(self):
        # 词条本身当别名：打环节里的一个词，要能定位到该环节
        self.assertEqual(catalog.expand("国家线")["category"], "分数线")
        self.assertIn("院校线", catalog.expand("国家线")["keywords"])
        self.assertEqual(catalog.expand("考研")["source"], "dict")
        # 节点的前一截也能命中（「补贴」要找到「补贴与人才政策」）
        self.assertTrue(catalog.match("补贴"))

    def test_natural_sentence_hits_node(self):
        got = catalog.expand("找外贸报关的单证要什么")
        self.assertEqual(got["source"], "dict")
        self.assertIn("单证", got["keywords"])


if __name__ == "__main__":
    unittest.main()
