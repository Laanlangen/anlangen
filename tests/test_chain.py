"""责任链台账：一条下达一条链，每一环都要指到人、量到天。

这些用例锁的是「背责」这件事能不能成立，而不是页面长什么样：
- 没人接手时，责任必须回到发布人（派活的问题，不是组员的问题）；
- 交付未验收时，责任必须落到组长，且这条链不能跟着窗口滑走；
- 逾期天数从截止日算，不是从「最后一次已读」算；
- 每一环的时间必须单调，停留天数之和要能对上「卡了多久」。
"""

import os
import sys
import tempfile
import unittest
from datetime import datetime, timedelta

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from anlangen.store import Store            # noqa: E402


class ChainTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.store = Store(os.path.join(self.dir, "c.db"),
                           audit_path=os.path.join(self.dir, "audit.jsonl"))
        self.lead, self.amy, self.ben = "p-lead", "p-amy", "p-ben"
        self.now = datetime.now()
        got = self.store.group_dispatch(self.lead, "周组长", "跨境合规专项", "占位任务", "", "", "task")
        self.gid = got["gid"]
        self.code = got["code"]
        self.store.group_join(self.code, self.amy, "Amy")
        self.store.group_join(self.code, self.ben, "Ben")
        # 建组用的占位下达删掉：计数断言要干净，不然「没人接手」永远是 2
        with self.store._lock:
            self.store._conn.execute("DELETE FROM group_posts WHERE gid=? AND title='占位任务'",
                                     (self.gid,))
            self.store._conn.commit()

    def tearDown(self):
        self.store.close()

    # ---------------- 造数：直接写时间，才能测「停了几天」 ----------------
    def post(self, title, days_ago, due_in=None, kind="task"):
        c = self.store._conn
        ts = (self.now - timedelta(days=days_ago)).isoformat(timespec="seconds")
        due = (self.now + timedelta(days=due_in)).date().isoformat() if due_in is not None else ""
        with self.store._lock:
            cur = c.execute(
                "INSERT INTO group_posts(gid,ts,sender,sender_name,kind,title,body,due,ref)"
                " VALUES(?,?,?,?,?,?,?,?,?)",
                (self.gid, ts, self.lead, "周组长", kind, title, "", due, "跨境合规专项"))
            c.commit()
            return cur.lastrowid

    def read(self, pid, person, read_days, ack_days=None, pct=0, prog_days=None):
        def t(d):
            return (self.now - timedelta(days=d)).isoformat(timespec="seconds") if d is not None else None
        with self.store._lock:
            self.store._conn.execute(
                "INSERT OR REPLACE INTO group_reads(post_id,person,read_at,ack_at,progress,progress_at)"
                " VALUES(?,?,?,?,?,?)",
                (pid, person, t(read_days), t(ack_days), pct, t(prog_days)))
            self.store._conn.commit()

    def only(self, days=30):
        d = self.store.enterprise_chain(days)
        return d, d["chains"]

    # ---------------- 三种「该谁动」 ----------------
    def test_unclaimed_blames_the_publisher(self):
        pid = self.post("欧盟 CBAM 口径", 4, due_in=-1)
        d, chains = self.only()
        c = [x for x in chains if x["id"] == pid][0]
        self.assertEqual(c["stage"], "issue")
        self.assertEqual(c["owner"]["pid"], self.lead)       # 责任回到发的人
        self.assertEqual(c["state"], "late")
        self.assertGreater(c["stall_days"], 3.5)
        self.assertGreater(c["late_days"], 0.5)              # 从截止日算，不是从发的那天
        self.assertEqual(d["counts"]["unclaimed"], 1)

    def test_claim_then_stall_points_at_the_member(self):
        pid = self.post("墨西哥 NOM 标签", 8, due_in=-2)
        self.read(pid, self.amy, 7.5)                        # 接了，但一直没交
        _, chains = self.only()
        c = [x for x in chains if x["id"] == pid][0]
        self.assertEqual(c["stage"], "claim")
        self.assertEqual(c["owner"]["pid"], self.amy)
        self.assertGreater(c["stall_days"], 7)

    def test_progress_without_delivery_is_still_delivery_stage(self):
        pid = self.post("沙特 SABER 续期", 6, due_in=5)
        self.read(pid, self.ben, 5.5, ack_days=5, pct=40, prog_days=4)
        _, chains = self.only()
        c = [x for x in chains if x["id"] == pid][0]
        self.assertEqual(c["stage"], "deliver")               # 做到 40% 也算在交付这一环
        self.assertEqual(c["owner"]["pid"], self.ben)
        self.assertEqual(c["state"], "open")                  # 还没过期
        self.assertAlmostEqual(c["stall_days"], 4, delta=0.2)

    def test_delivered_but_unverified_blames_the_lead(self):
        pid = self.post("越南原产地证", 7, due_in=-3)
        self.read(pid, self.amy, 6.5, ack_days=6, pct=100, prog_days=3)
        d, chains = self.only()
        c = [x for x in chains if x["id"] == pid][0]
        self.assertEqual(c["state"], "unverified")
        self.assertEqual(c["stage"], "accept")
        self.assertEqual(c["owner"]["pid"], self.lead)
        self.assertEqual(d["counts"]["unverified"], 1)
        self.assertFalse(c["accepted"])

    def test_lead_accept_closes_the_chain(self):
        pid = self.post("巴西 ANVISA 清单", 6, due_in=3)
        self.read(pid, self.amy, 5.5, ack_days=5, pct=100, prog_days=4)
        self.read(pid, self.lead, 3)                          # 组长在交付之后看过
        d, chains = self.only()
        c = [x for x in chains if x["id"] == pid][0]
        self.assertTrue(c["accepted"])
        self.assertEqual(c["state"], "done")
        self.assertEqual(c["owner"]["why"], "已验收闭环")
        self.assertEqual(d["counts"]["closed"], 1)
        self.assertFalse([s for s in c["steps"] if s["open"]])   # 走完的链没有「当前格」

    # ---------------- 窗口与老账 ----------------
    def test_unclosed_old_chain_never_slides_away(self):
        pid = self.post("去年遗留：越南追溯", 45, due_in=-30)
        self.read(pid, self.amy, 44, ack_days=40, pct=60, prog_days=38)
        d, chains = self.only(days=7)
        c = [x for x in chains if x["id"] == pid][0]
        self.assertTrue(c["aged"])                            # 比窗口还老
        self.assertGreater(c["late_days"], 25)
        self.assertEqual(d["counts"]["aged"], 1)

    def test_closed_old_chain_is_left_out(self):
        pid = self.post("上季度已验收", 60, due_in=-40)
        self.read(pid, self.amy, 59, ack_days=58, pct=100, prog_days=55)
        self.read(pid, self.lead, 50)
        _, chains = self.only(days=7)
        self.assertFalse([x for x in chains if x["id"] == pid])

    # ---------------- 口径 ----------------
    def test_every_chain_tells_one_story(self):
        a = self.post("A", 5, due_in=-1)
        self.read(a, self.amy, 4, ack_days=3, pct=50, prog_days=2)
        b = self.post("B", 3, due_in=4)
        self.read(b, self.ben, 2, ack_days=2, pct=100, prog_days=1)
        c = self.post("C", 2, due_in=5)
        d, chains = self.only()
        self.assertEqual(d["counts"]["all"], len(d["chains"]))
        self.assertEqual(d["counts"]["all"], d["counts"]["closed"] + d["counts"]["open"])
        for ch in chains:
            ats = [s["at"] for s in ch["steps"]]
            self.assertEqual(ats, sorted(ats))                 # 时间必须单调
            self.assertEqual(ch["steps"][0]["stage"], "issue")
            # 各环停留之和 = 从下达到现在；最后一格（还没走完的）的停留 = 卡了多久
            span = sum(s["days"] for s in ch["steps"])
            age = (datetime.now() - datetime.fromisoformat(ch["issued_at"])).total_seconds() / 86400
            self.assertAlmostEqual(span, age, delta=0.2)
            if ch["state"] not in ("done", "late_done"):
                self.assertAlmostEqual(ch["steps"][-1]["days"], ch["stall_days"], delta=0.2)
        self.assertEqual(len([x for x in chains if x["id"] == c]), 1)

    def test_bottleneck_counts_open_stalls(self):
        # 只算走完的环节会把「压了 30 天没交付」漏掉，于是显示「交付很快」——这是错的
        p1 = self.post("压住的", 30, due_in=-20)
        self.read(p1, self.amy, 29, ack_days=28, pct=50, prog_days=25)
        d, _ = self.only()
        dl = [b for b in d["bottlenecks"] if b["stage"] == "deliver"][0]
        self.assertIsNotNone(dl["avg_days"])
        self.assertGreater(dl["avg_days"], 20)
        self.assertGreaterEqual(dl["open"], 1)

    def test_filters_by_person_and_state(self):
        a = self.post("未接手的", 3, due_in=-1)
        b = self.post("Amy 卡住的", 4, due_in=3)
        self.read(b, self.amy, 3, ack_days=3, pct=20, prog_days=2)
        d = self.store.enterprise_chain(30, who=self.amy)
        self.assertTrue(d["chains"])
        self.assertTrue(all(c["owner"]["pid"] == self.amy for c in d["chains"]))
        self.assertEqual(d["all"], self.store.enterprise_chain(30)["all"])   # 计数不随筛选缩水
        late = self.store.enterprise_chain(30, state="late")
        self.assertIn(a, [c["id"] for c in late["chains"]])
        self.assertNotIn(b, [c["id"] for c in late["chains"]])

    def test_empty_store_says_what_to_do(self):
        s = Store(os.path.join(self.dir, "empty.db"))
        d = s.enterprise_chain(7)
        self.assertEqual(d["chains"], [])
        self.assertEqual(d["counts"]["all"], 0)
        self.assertTrue(d["narrative"])
        self.assertEqual(len(d["stages"]), 5)
        s.close()


if __name__ == "__main__":
    unittest.main()
