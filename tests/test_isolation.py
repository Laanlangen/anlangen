"""同一个链接分发给朋友时，各自的数据必须互不可见。

覆盖：信源按人隔离（同一个站两个人各存一份）、待办与日程隔离、
批量操作只影响自己、日报按人取、匿名不落进站主那一格。
"""

import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from anlangen.models import Source            # noqa: E402
from anlangen.store import Store              # noqa: E402


class IsolationTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.store = Store(os.path.join(self.dir, "t.db"),
                           audit_path=os.path.join(self.dir, "audit.jsonl"))

    def tearDown(self):
        self.store.close()
        for f in os.listdir(self.dir):
            try:
                os.remove(os.path.join(self.dir, f))
            except OSError:
                pass
        try:
            os.rmdir(self.dir)
        except OSError:
            pass

    def src(self, url, cat="自定义"):
        s = Source(url=url, category=cat)
        s.enabled = True
        return s

    def test_same_site_two_people(self):
        a, b = "p-alice", "p-bob"
        self.store.put_source(self.src("https://a.example"), a)
        self.store.put_source(self.src("https://a.example"), b)
        self.store.put_source(self.src("https://b.example"), a)
        self.assertEqual(len(self.store.get_sources(a)), 2)
        self.assertEqual(len(self.store.get_sources(b)), 1)
        self.assertEqual([s.url for s in self.store.get_sources(b)],
                         ["https://a.example"])
        # 站主视角（不过滤）能看到两条不同的记录
        self.assertEqual(len(self.store.get_sources(None)), 3)
        self.assertEqual(self.store.count_sources(a), 2)

    def test_bulk_only_touches_owner(self):
        a, b = "p-a", "p-b"
        self.store.put_source(self.src("https://x.example"), a)
        self.store.put_source(self.src("https://x.example"), b)
        r = self.store.bulk("delete", ["https://x.example"], a)
        self.assertEqual(r["affected"], 1)
        self.assertEqual(self.store.count_sources(a), 0)
        self.assertEqual(self.store.count_sources(b), 1)

    def test_todos_and_blocks(self):
        a, b = "p-a", "p-b"
        self.store.put_todo("2026-12-13", "A 的事", a)
        self.store.put_todo("2026-12-13", "B 的事", b)
        self.assertEqual(len(self.store.get_todos("", a)), 1)
        self.assertEqual(self.store.get_todos("", b)[0]["text"], "B 的事")
        # 不能删别人的
        bid = self.store.get_todos("", b)[0]["id"]
        self.assertFalse(self.store.del_todo(bid, a))
        self.assertTrue(self.store.del_todo(bid, b))

        wid = self.store.put_block(1, 9, 11, "A 的时段", a)
        self.assertEqual(len(self.store.get_blocks(b)), 0)
        self.assertFalse(self.store.del_block(wid, b))
        self.assertTrue(self.store.del_block(wid, a))

    def test_anonymous_bucket_is_separate(self):
        self.store.put_source(self.src("https://mine.example"), "")
        self.assertEqual(len(self.store.get_sources("anon")), 0)
        self.assertEqual(len(self.store.get_sources("")), 1)

    def test_audit_scoped(self):
        self.store.owner_context("p-a")
        self.store.audit({"event": "fetch", "url": "https://a.example"})
        self.store.owner_context("p-b")
        self.store.audit({"event": "fetch", "url": "https://b.example"})
        self.store.owner_context("")
        self.assertEqual(len(self.store.read_audit(owner="p-a")), 1)
        self.assertEqual(len(self.store.read_audit(owner="p-b")), 1)
        self.assertEqual(len(self.store.read_audit()), 2)

    def test_report_per_owner(self):
        self.store.put_kv("report:p-a", "# A 的日报")
        self.assertEqual(self.store.get_kv("report:p-b", ""), "")
        self.assertEqual(self.store.get_kv("report:p-a"), "# A 的日报")


if __name__ == "__main__":
    unittest.main()
