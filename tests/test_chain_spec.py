"""流程不能被五个环节锁死。

真实的施工/交付流程比「下达-接手-确认-交付-验收」长，还有机器根本看不见的环节
（勘察、会签、自检）。这套用例守两件事：

1. spec 可以改长、改名字，台阶/漏斗/标签跟着变，不用改代码；
2. 机器看不出来的环，由人手工推进，**人和时间都要落账**——否则「推进」等于刷进度。
"""

import os
import sys
import tempfile
import unittest
from datetime import datetime, timedelta

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from anlangen.store import Store            # noqa: E402


SPEC7 = {
    "name": "施工七环",
    "stages": [
        {"id": "issue", "label": "下达", "sla": 0},
        {"id": "claim", "label": "接单", "sla": 1},
        {"id": "survey", "label": "勘察", "sla": 2},
        {"id": "quote", "label": "报价", "sla": 2},
        {"id": "build", "label": "施工", "sla": 5},
        {"id": "deliver", "label": "交付", "sla": 0},
        {"id": "accept", "label": "验收", "sla": 1},
    ],
}


class ChainSpecTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.store = Store(os.path.join(self.dir, "s.db"),
                           audit_path=os.path.join(self.dir, "audit.jsonl"))
        self.now = datetime.now()
        got = self.store.group_dispatch("p-lead", "周组长", "厂房改造", "占位", "", "", "task")
        self.gid, self.code = got["gid"], got["code"]
        self.store.group_join(self.code, "p-amy", "Amy")
        with self.store._lock:
            self.store._conn.execute("DELETE FROM group_posts WHERE title='占位'")
            self.store._conn.commit()

    def tearDown(self):
        self.store.close()

    def post(self, title, days_ago):
        ts = (self.now - timedelta(days=days_ago)).isoformat(timespec="seconds")
        with self.store._lock:
            cur = self.store._conn.execute(
                "INSERT INTO group_posts(gid,ts,sender,sender_name,kind,title,body,due,ref)"
                " VALUES(?,?,?,?,?,?,?,?,?)",
                (self.gid, ts, "p-lead", "周组长", "task", title, "", "", "厂房改造"))
            self.store._conn.commit()
            return cur.lastrowid

    def read(self, pid, person, days_ago, ack=None, pct=0):
        def t(d):
            return (self.now - timedelta(days=d)).isoformat(timespec="seconds") if d is not None else None
        with self.store._lock:
            self.store._conn.execute(
                "INSERT OR REPLACE INTO group_reads(post_id,person,read_at,ack_at,progress,progress_at)"
                " VALUES(?,?,?,?,?,?)", (pid, person, t(days_ago), t(ack), pct, t(days_ago)))
            self.store._conn.commit()

    def chain(self, pid):
        d = self.store.enterprise_chain(30)
        return d, [c for c in d["chains"] if c["id"] == pid][0]

    # ---- 1. 流程可以改长，标签跟着走 -------------------------------------
    def test_spec_expands_beyond_five_stages(self):
        self.store.set_chain_spec(SPEC7)
        pid = self.post("1 号厂房防水", 3)
        d, c = self.chain(pid)
        self.assertEqual([s["label"] for s in d["stages"]],
                         ["下达", "接单", "勘察", "报价", "施工", "交付", "验收"])
        self.assertEqual(len(d["stages"]), 7)
        self.assertEqual(c["stage"], "issue")
        self.assertEqual(c["stage_label"], "下达")

    def test_default_spec_is_still_five(self):
        d = self.store.enterprise_chain(30)
        self.assertEqual(len(d["stages"]), 5)
        self.assertEqual(d["spec"]["name"], "默认五环")

    # ---- 2. 手工推进：走到哪一环，责任就挂到那一环 -----------------------
    def test_manual_step_moves_the_chain_and_keeps_the_person(self):
        self.store.set_chain_spec(SPEC7)
        pid = self.post("2 号厂房钢结构", 4)
        self.read(pid, "p-amy", 3)               # Amy 只接了单（确认完就算在交付环）
        _, c0 = self.chain(pid)
        self.assertEqual(c0["stage"], "claim")

        ok = self.store.add_chain_step(pid, "survey", "p-amy", "Amy", "现场量过了")
        self.assertTrue(ok)
        _, c1 = self.chain(pid)
        self.assertEqual(c1["stage"], "survey")
        self.assertEqual(c1["stage_label"], "勘察")
        self.assertEqual(c1["owner"]["pid"], "p-amy")     # 卡在谁那就写谁
        step = [s for s in c1["steps"] if s["stage"] == "survey"][0]
        self.assertEqual(step["who"], "Amy")
        self.assertTrue(step["at"])
        self.assertTrue(step["open"])                      # 这一环是当前格

    def test_manual_step_is_idempotent_and_revocable(self):
        self.store.set_chain_spec(SPEC7)
        pid = self.post("3 号厂房配电", 2)
        self.assertTrue(self.store.add_chain_step(pid, "survey", "p-amy", "Amy"))
        self.assertFalse(self.store.add_chain_step(pid, "survey", "p-ben", "Ben"),
                         "同一环不能记两次，否则第一次的责任人被覆盖")
        _, c = self.chain(pid)
        self.assertEqual([s for s in c["steps"] if s["stage"] == "survey"][0]["who"], "Amy")
        self.assertTrue(self.store.del_chain_step(pid, "survey"))
        _, c2 = self.chain(pid)
        self.assertFalse([s for s in c2["steps"] if s["stage"] == "survey"],
                         "点错了要能撤，不然没人敢用")

    # ---- 3. 漏斗与瓶颈按 spec 出，不再写死五列 ---------------------------
    def test_bottlenecks_follow_spec(self):
        self.store.set_chain_spec(SPEC7)
        pid = self.post("4 号厂房屋面", 5)
        self.store.add_chain_step(pid, "survey", "p-amy", "Amy")
        d, _ = self.chain(pid)
        self.assertEqual([b["stage"] for b in d["bottlenecks"]],
                         ["issue", "claim", "survey", "quote", "build", "deliver", "accept"])
        self.assertEqual([b["label"] for b in d["bottlenecks"]][2], "勘察")

    # ---- 4. 坏 spec 不许把台账打崩 ---------------------------------------
    def test_broken_spec_falls_back_to_default(self):
        self.store.set_chain_spec({"name": "坏的", "stages": [{"id": "issue"}]})
        d = self.store.enterprise_chain(30)
        self.assertEqual(len(d["stages"]), 5, "少于两环的 spec 视为无效，回落默认五环")
        self.store.set_chain_spec({"name": "重复", "stages": [
            {"id": "a", "label": "一"}, {"id": "a", "label": "重复"}, {"id": "b", "label": "二"}]})
        d2 = self.store.enterprise_chain(30)
        self.assertEqual([s["key"] for s in d2["stages"]], ["a", "b"], "同 id 只留第一个")


if __name__ == "__main__":
    unittest.main()
