"""小组 / 下达 / 已读回执：企业侧最小的协作闭环。

覆盖：建组与邀请码加入、非组员不能发也不能确认、已读与确认分开记、
回执统计（应读人数不含发起人）、管理者监控只出工作侧计数。
"""

import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from anlangen.store import Store            # noqa: E402


class GroupTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.store = Store(os.path.join(self.dir, "g.db"),
                           audit_path=os.path.join(self.dir, "audit.jsonl"))
        self.lead = "p-lead"
        self.m1, self.m2 = "p-amy", "p-ben"
        got = self.store.group_create("LQA 术语组", self.lead, "组长")
        self.gid, self.code = got["gid"], got["code"]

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

    def test_create_and_join(self):
        self.assertEqual(len(self.code) >= 6, True)
        self.assertTrue(self.store.group_join(self.code.lower(), self.m1, "Amy")["ok"])
        g = self.store.group_of(self.m1)
        self.assertTrue(g["in_group"])
        self.assertEqual(g["name"], "LQA 术语组")
        self.assertEqual(len(g["members"]), 2)
        self.assertEqual([m["role"] for m in g["members"]][0], "lead")

    def test_bad_code(self):
        r = self.store.group_join("NOPE123", self.m1, "Amy")
        self.assertFalse(r["ok"])
        self.assertFalse(self.store.group_of(self.m1)["in_group"])

    def test_stranger_cannot_post_or_ack(self):
        self.store.group_join(self.code, self.m1, "Amy")
        pid = self.store.group_post(self.gid, self.lead, "组长", "task",
                                    "把术语表过一遍", "重点看 API 章节")["id"]
        # 不在组里的人：发不了，也确认不了
        self.assertFalse(self.store.group_post(self.gid, "p-zed", "Zed",
                                               "note", "混进来")["ok"])
        self.assertFalse(self.store.group_mark(pid, "p-zed", ack=True)["ok"])

    def test_read_then_ack(self):
        self.store.group_join(self.code, self.m1, "Amy")
        self.store.group_join(self.code, self.m2, "Ben")
        pid = self.store.group_post(self.gid, self.lead, "组长", "task",
                                    "交一份简报", "")["id"]
        # 发起人默认算已读，但不该算「确认」
        g = self.store.group_of(self.m1)
        post = next(p for p in g["posts"] if p["id"] == pid)
        # 发起人自己那一格不算「已读」，回执只统计别人
        self.assertEqual(post["read_n"], 0)
        self.assertEqual(post["ack_n"], 0)
        self.assertEqual(g["need_ack"], 1)
        self.assertEqual(g["unread"], 1)

        self.store.group_mark(pid, self.m1)                 # 只读
        g = self.store.group_of(self.m2)
        post = next(p for p in g["posts"] if p["id"] == pid)
        self.assertEqual(post["read_n"], 1)
        self.assertEqual(post["ack_n"], 0)
        self.assertEqual(g["unread"], 1)                    # Ben 还没读

        self.store.group_mark(pid, self.m1, ack=True)       # 读了再确认
        self.store.group_mark(pid, self.m2, ack=True)       # 直接确认也算已读
        g = self.store.group_of(self.m1)
        post = next(p for p in g["posts"] if p["id"] == pid)
        self.assertEqual(post["ack_n"], 2)                  # 两个组员都确认了
        self.assertEqual(post["read_n"], 2)
        self.assertTrue(post["mine"].get("ack_at"))
        self.assertEqual(g["need_ack"], 0)

    def test_digest_is_a_post(self):
        self.store.group_join(self.code, self.m1, "Amy")
        r = self.store.group_post(self.gid, self.m1, "Amy", "digest",
                                  "第 4 条情报 · 交付", "· 某站更新了报价页")
        self.assertTrue(r["ok"])
        g = self.store.group_of(self.m1)
        self.assertEqual(g["posts"][0]["kind"], "digest")
        self.assertEqual(g["posts"][0]["is_mine"], True)

    def test_console_counts(self):
        self.store.group_join(self.code, self.m1, "Amy")
        self.store.group_join(self.code, self.m2, "Ben")
        pid = self.store.group_post(self.gid, self.lead, "组长", "doc",
                                    "术语表 v2", "", link="https://x.example/glossary")["id"]
        self.store.group_mark(pid, self.m1, ack=True)
        ov = self.store.group_console(7)
        self.assertEqual(ov["stats"]["people"], 3)
        self.assertEqual(ov["stats"]["tasks"], 1)
        # 应确认 = 3 人 - 发起人 = 2；实际确认 1（组长自己那格不算应确认）
        self.assertEqual(ov["stats"]["ack_rate"], 50.0)
        row = next(m for m in ov["members"] if m["person"] == self.m2)
        self.assertEqual(row["unread"], 1)
        self.assertEqual(row["group"], "LQA 术语组")
        post = next(p for p in ov["posts"] if p["id"] == pid)
        self.assertIn(self.m1, post["ack"])
        self.assertEqual(post["total"], 3)

    def test_one_person_one_group(self):
        self.store.group_join(self.code, self.m1, "Amy")
        other = self.store.group_create("另一个组", self.m2, "Ben")
        self.store.group_join(other["code"], self.m1, "Amy")
        # 先加入的那个组优先，不会因为加入第二个组而串数据
        self.assertEqual(self.store.group_of(self.m1)["gid"], self.gid)


if __name__ == "__main__":
    unittest.main()
