"""造一组演示用的责任链，看完一条命令清掉。

    python tools/seed_demo.py            # 造 4 个人 + 5 条链（各停在不同环节）
    python tools/seed_demo.py --clear    # 全部删除，库回到干净状态

为什么要这个脚本：责任链的页面只有在「有人卡住、有人逾期、有人交付了没人验收」时才看得出
它跟 IM 的差别。空库上截图只能看到空状态，没法验收。
"""

import argparse
import os
import sys
from datetime import datetime, timedelta

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from anlangen.store import Store          # noqa: E402

GROUP = "g-demo-chain"
PEOPLE = ["p-demo-lead", "p-demo-amy", "p-demo-ben", "p-demo-cat"]


def clear(s: Store) -> None:
    c = s._conn
    with s._lock:
        ids = [r[0] for r in c.execute("SELECT id FROM group_posts WHERE gid=?", (GROUP,))]
        for pid in ids:
            c.execute("DELETE FROM group_reads WHERE post_id=?", (pid,))
        c.execute("DELETE FROM group_posts WHERE gid=?", (GROUP,))
        c.execute("DELETE FROM group_members WHERE gid=?", (GROUP,))
        c.execute("DELETE FROM groups WHERE gid=?", (GROUP,))
        for p in PEOPLE:
            c.execute("DELETE FROM persons WHERE person=?", (p,))
            c.execute("DELETE FROM events WHERE vid=?", ("v-" + p,))
            c.execute("DELETE FROM visits WHERE vid=?", ("v-" + p,))
        c.commit()


def seed(s: Store) -> None:
    c = s._conn
    now = datetime.now()

    def iso(d):
        return d.isoformat(timespec="seconds")

    with s._lock:
        c.execute("INSERT OR REPLACE INTO groups(gid,name,code,owner,project,share_pool,created_at)"
                  " VALUES(?,?,?,?,?,?,?)",
                  (GROUP, "演示-出海项目组", "DEMOCHN", PEOPLE[0], "跨境合规专项", 1, iso(now)))
        for pid, shown, role in ((PEOPLE[0], "演示-周组长", "lead"), (PEOPLE[1], "演示-Amy", "member"),
                                 (PEOPLE[2], "演示-Ben", "member"), (PEOPLE[3], "演示-Cathy", "member")):
            c.execute("INSERT OR REPLACE INTO group_members(gid,person,role,shown,joined_at,last_seen)"
                      " VALUES(?,?,?,?,?,?)",
                      (GROUP, pid, role, shown, iso(now - timedelta(days=20)), iso(now)))
        c.commit()

    def post(ts, title, due):
        with s._lock:
            cur = c.execute(
                "INSERT INTO group_posts(gid,ts,sender,sender_name,kind,title,body,due,ref)"
                " VALUES(?,?,?,?,?,?,?,?,?)",
                (GROUP, iso(ts), PEOPLE[0], "演示-周组长", "task", title, "", due, "跨境合规专项"))
            c.commit()
            return cur.lastrowid

    def rd(pid, person, read, ack=None, pct=0, prog=None):
        with s._lock:
            c.execute("INSERT OR REPLACE INTO group_reads(post_id,person,read_at,ack_at,"
                      "progress,progress_at) VALUES(?,?,?,?,?,?)",
                      (pid, person, iso(read) if read else None, iso(ack) if ack else None,
                       pct, iso(prog) if prog else None))
            c.commit()

    def day(n):
        return (now - timedelta(days=n)).date().isoformat()

    # 1 已按期闭环
    p = post(now - timedelta(days=6), "巴西 ANVISA 认证清单核对", day(3))
    rd(p, PEOPLE[1], now - timedelta(days=5, hours=22), now - timedelta(days=5, hours=23), 100,
       now - timedelta(days=4))
    rd(p, PEOPLE[0], now - timedelta(days=3))
    # 2 逾期、只做到 40%
    p = post(now - timedelta(days=9), "墨西哥 NOM 标签新规影响面", day(2))
    rd(p, PEOPLE[2], now - timedelta(days=8), now - timedelta(days=7), 40, now - timedelta(days=5))
    rd(p, PEOPLE[1], now - timedelta(days=8))
    # 3 发出去没人接手
    post(now - timedelta(days=4), "欧盟 CBAM 过渡期申报口径", day(1))
    # 4 交付了没人验收
    p = post(now - timedelta(days=7), "沙特 SABER 证书续期", day(2))
    rd(p, PEOPLE[3], now - timedelta(days=7, hours=-3), now - timedelta(days=7), 100,
       now - timedelta(days=3))
    # 5 比窗口还老、仍未闭环
    p = post(now - timedelta(days=45), "越南原产地证追溯（去年遗留）", day(30))
    rd(p, PEOPLE[1], now - timedelta(days=44), now - timedelta(days=40), 60,
       now - timedelta(days=38))
    print("已造：4 个人 / 5 条链（打开 /enterprise?mode=chain 看）")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--clear", action="store_true")
    ap.add_argument("--db", default=os.path.join(os.path.dirname(os.path.dirname(
        os.path.abspath(__file__))), "data", "store.db"))
    a = ap.parse_args()
    st = Store(a.db)
    if a.clear:
        clear(st)
        print("演示数据已清空")
    else:
        clear(st)
        seed(st)
    st.close()
