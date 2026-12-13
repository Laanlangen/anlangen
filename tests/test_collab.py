"""下发即建组 / 进度百分比 / 共享信源池 / 网站库自定义分组。

这四件事是「企业侧真的省钱」的部分：不用建群发邀请码、能看到做到几成、
组长圈一次全组可采、网站库能按自己的口径分组。
"""

import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from anlangen.models import Source            # noqa: E402
from anlangen.store import Store              # noqa: E402


class CollabTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.store = Store(os.path.join(self.dir, "c.db"),
                           audit_path=os.path.join(self.dir, "audit.jsonl"))
        self.lead, self.m1 = "p-lead", "p-amy"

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

    def src(self, url):
        s = Source(url=url, category="自定义")
        s.enabled = True
        return s

    def test_dispatch_without_code(self):
        """下发即建组：给一件事，就有一条链接，不用先发邀请码。"""
        got = self.store.group_dispatch(self.lead, "我", "第三章 LQA 返修",
                                        "3.1–3.4 术语核对", "冲突项标红", "2026-12-20")
        self.assertTrue(got["ok"])
        self.assertTrue(got["code"])
        self.assertTrue(got["link"].startswith("/?g="))
        self.store.group_join(got["code"], self.m1, "Amy")
        g = self.store.group_of(self.m1)
        self.assertTrue(g["in_group"])
        self.assertEqual(g["project"], "第三章 LQA 返修")
        self.assertEqual(len(g["posts"]), 1)
        self.assertEqual(g["posts"][0]["kind"], "task")
        self.assertEqual(g["need_ack"], 1)

    def test_same_project_reuses_group(self):
        """同一个项目名再下发一次：落在同一条链上，不会建出一堆重名组。"""
        a = self.store.group_dispatch(self.lead, "我", "第三章 LQA 返修", "第一件")
        b = self.store.group_dispatch(self.lead, "我", "第三章 LQA 返修", "第二件")
        self.assertEqual(a["gid"], b["gid"])
        self.assertEqual(len(self.store.group_of(self.lead)["posts"]), 2)
        self.assertEqual(len([x for x in self.store.site_groups(self.lead)]), 0)

    def test_progress_percent(self):
        got = self.store.group_dispatch(self.lead, "我", "返修", "核对术语")
        self.store.group_join(got["code"], self.m1, "Amy")
        self.store.group_progress(got["id"], self.m1, 50)
        g = self.store.group_of(self.lead)
        post = g["posts"][0]
        self.assertEqual(post["progress"], 50)
        self.store.group_progress(got["id"], self.m1, 100)
        self.assertEqual(self.store.group_of(self.lead)["posts"][0]["progress"], 100)
        # 越界会被夹住，不会出现 130%
        self.store.group_progress(got["id"], self.m1, 130)
        self.assertEqual(self.store.group_of(self.lead)["posts"][0]["progress"], 100)

    def test_progress_rejects_stranger(self):
        got = self.store.group_dispatch(self.lead, "我", "返修", "核对术语")
        self.assertFalse(self.store.group_progress(got["id"], "p-zed", 50)["ok"])

    def test_share_pool_merges_sources(self):
        """组长圈一次，全组可采——省的是重复劳动。"""
        for u in ("https://a.example", "https://b.example"):
            self.store.put_source(self.src(u), self.lead)
        self.store.put_source(self.src("https://own.example"), self.m1)
        got = self.store.group_dispatch(self.lead, "我", "外贸询盘", "盯一下新询盘")
        self.store.group_join(got["code"], self.m1, "Amy")

        # 没开共享：只看自己的 1 个
        self.assertEqual(len(self.store.get_sources(self.m1, include_shared=True)), 1)
        # 开了共享：自己的 1 个 + 组长的 2 个
        self.assertTrue(self.store.group_share_pool(got["gid"], self.lead, True)["ok"])
        urls = {s.url for s in self.store.get_sources(self.m1, include_shared=True)}
        self.assertEqual(urls, {"https://a.example", "https://b.example", "https://own.example"})
        # 重叠的站只留一份
        self.store.put_source(self.src("https://a.example"), self.m1)
        urls2 = [s.url for s in self.store.get_sources(self.m1, include_shared=True)]
        self.assertEqual(len(urls2), 3)

    def test_only_lead_can_share(self):
        got = self.store.group_dispatch(self.lead, "我", "返修", "核对")
        self.store.group_join(got["code"], self.m1, "Amy")
        self.assertFalse(self.store.group_share_pool(got["gid"], self.m1, True)["ok"])

    def test_site_groups_crud(self):
        self.store.site_group_op("create", self.lead, "LQA 术语站")
        r = self.store.site_group_op("add", self.lead, "LQA 术语站",
                                     ["https://a.example", "https://b.example"])
        self.assertTrue(r["ok"])
        self.assertEqual(self.store.site_groups(self.lead)[0]["count"], 2)
        self.store.site_group_op("remove", self.lead, "LQA 术语站", ["https://a.example"])
        self.assertEqual(self.store.site_groups(self.lead)[0]["count"], 1)
        self.store.site_group_op("rename", self.lead, "LQA 术语站", [], "术语与审校")
        self.assertEqual(self.store.site_groups(self.lead)[0]["name"], "术语与审校")
        self.store.site_group_op("delete", self.lead, "术语与审校")
        self.assertEqual(self.store.site_groups(self.lead), [])
        # 分组是每个人的：别人看不到你的分组
        self.assertEqual(self.store.site_groups(self.m1), [])

    def test_console_projects_tree(self):
        got = self.store.group_dispatch(self.lead, "我", "返修", "核对术语")
        self.store.group_join(got["code"], self.m1, "Amy")
        self.store.group_progress(got["id"], self.m1, 50)
        ov = self.store.group_console(7)
        pj = ov["projects"][0]
        self.assertEqual(pj["project"], "返修")
        self.assertEqual(len(pj["members"]), 2)
        self.assertEqual(pj["tasks"][0]["progress"], 50)
        self.assertEqual(pj["progress"], 50)
        row = next(m for m in ov["members"] if m["person"] == self.m1)
        self.assertEqual(row["progress"], 50)


if __name__ == "__main__":
    unittest.main()
