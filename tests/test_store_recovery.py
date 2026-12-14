"""坏库自救：一个损坏的 sqlite 文件不能把整站带走。

托管环境会在写盘中途挂起实例，SQLite 停在半截是真实会发生的。
以前这里直接抛异常，结果是 /  /enterprise  /owner 一起 502，
用户看到「打不开」却拿不到任何线索。现在的口径：
隔离原文件 → 起空库 → stderr 说清原文件在哪。不静默丢数据，也不装作没事。
"""

import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from anlangen.store import Store            # noqa: E402


class CorruptDbTest(unittest.TestCase):
    def test_corrupt_file_is_quarantined_not_fatal(self):
        d = tempfile.mkdtemp()
        p = os.path.join(d, "store.db")
        with open(p, "wb") as f:
            f.write(b"not a sqlite database" * 64)

        s = Store(p)                       # 不允许抛
        self.assertEqual(s.doc_count(), 0)
        kept = [f for f in os.listdir(d) if ".corrupt-" in f]
        self.assertTrue(kept, "原文件必须留档，不能直接删除")
        self.assertTrue(os.path.getsize(os.path.join(d, kept[0])) > 0)
        self.assertEqual(s.token_verify()["ok"], True)
        s.close()

        # 重建后的库要能正常再开一次（不能每次启动都判坏）
        s2 = Store(p)
        self.assertEqual(s2.doc_count(), 0)
        s2.close()


if __name__ == "__main__":
    unittest.main()
