"""令牌即身份 + 备案台账：能不能追到点、能不能证明没被改过。

这些用例锁三件事：
- 令牌是「谁」而不只是「口令」：每张带 tid/role/企业，能吊销、能查使用次数；
- 每一次校验都留痕，失败的也留（只记成功，追责时一定缺一半）；
- 台账是哈希链，改一行就断，且能指出断在第几条——这才是「可举证」的技术基础。
"""

import json
import os
import sys
import tempfile
import unittest
from datetime import datetime

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from anlangen.store import Store            # noqa: E402


class TokenTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.store = Store(os.path.join(self.dir, "t.db"),
                           audit_path=os.path.join(self.dir, "audit.jsonl"))
        self.store.token_ensure_legacy("legacy-token-123")

    def tearDown(self):
        self.store.close()

    # ---------------- 身份 ----------------
    def test_legacy_token_is_registered_as_owner(self):
        got = self.store.token_check("legacy-token-123", "/api/enterprise/overview", "1.2.3.4", "UA")
        self.assertIsNotNone(got, "老令牌必须还能用，否则升级即断服")
        self.assertEqual(got["role"], "owner")
        self.assertEqual(got["tid"], "tk_owner")
        self.assertTrue(got["legacy"])
        # 登记只做一次，重复调用不能刷出多张
        self.store.token_ensure_legacy("legacy-token-123")
        self.assertEqual(len([t for t in self.store.token_list() if t["tid"] == "tk_owner"]), 1)

    def test_new_token_works_once_and_is_not_stored_in_plaintext(self):
        got = self.store.token_new("张三 · 施工组", "某某进出口", "operator")
        plain = got["token"]
        self.assertTrue(plain.startswith("anl_"))
        ident = self.store.token_check(plain, "/api/enterprise/chain", "10.0.0.1", "UA")
        self.assertEqual(ident["tid"], got["tid"])
        self.assertEqual(ident["role"], "operator")
        # 库里不能有明文：拿原始库文件搜一遍
        with open(self.store.db_path, "rb") as f:
            raw = f.read()
        self.assertNotIn(plain.encode(), raw)
        row = [t for t in self.store.token_list() if t["tid"] == got["tid"]][0]
        self.assertEqual(row["uses"], 1)
        self.assertTrue(row["last_used"])

    def test_revoke_takes_effect_immediately(self):
        got = self.store.token_new("离职的人", "", "operator")
        self.assertTrue(self.store.token_revoke(got["tid"], "tk_owner", "人走了"))
        self.assertIsNone(self.store.token_check(got["token"], "/api/x", "1.1.1.1", "UA"))
        row = [t for t in self.store.token_list() if t["tid"] == got["tid"]][0]
        self.assertEqual(row["status"], "revoked")
        self.assertTrue(row["revoked_at"])
        # 已吊销的令牌不能因为「老令牌兜底」被重新激活
        self.assertIsNone(self.store.token_check(got["token"]))

    # ---------------- 留痕 ----------------
    def test_denied_attempts_are_recorded(self):
        self.assertIsNone(self.store.token_check("not-a-token", "/api/enterprise/overview", "9.9.9.9", "UA"))
        rows = self.store.token_ledger(50, action="deny")
        self.assertTrue(rows, "失败尝试必须留痕，否则只能看到成功的那一半")
        self.assertEqual(rows[0]["ip"], "9.9.9.9")
        self.assertIn("未知令牌", rows[0]["detail"])

    def test_same_minute_polling_does_not_flood_ledger(self):
        got = self.store.token_new("轮询", "", "operator")
        for _ in range(8):
            self.store.token_check(got["token"], "/api/enterprise/chain", "1.1.1.1", "UA")
        rows = self.store.token_ledger(100)
        self.assertEqual(len([r for r in rows if r["action"] == "use"]), 1,
                         "同一分钟同一接口只记一条，否则仪表盘会把台账淹掉")
        # 但次数要照实累计
        row = [t for t in self.store.token_list() if t["tid"] == got["tid"]][0]
        self.assertEqual(row["uses"], 8)

    # ---------------- 哈希链 ----------------
    def test_chain_verifies_and_detects_tampering(self):
        got = self.store.token_new("施工组", "", "operator")
        self.store.token_check(got["token"], "/api/enterprise/chain", "2.2.2.2", "UA")
        self.store.token_revoke(got["tid"], "tk_owner", "换人")
        ok = self.store.token_verify()
        self.assertTrue(ok["ok"])
        self.assertGreaterEqual(ok["total"], 4)

        # 静默改一条说明（最容易被动手脚的地方）
        with self.store._lock:
            self.store._conn.execute(
                "UPDATE token_ledger SET detail='事后补的说明' WHERE action='revoke'")
            self.store._conn.commit()
        bad = self.store.token_verify()
        self.assertFalse(bad["ok"])
        self.assertIsNotNone(bad["broken"])
        self.assertLess(bad["checked"], bad["total"], "断了之后的记录不能再当作已核对")

    def test_export_contains_verify_and_no_plaintext(self):
        got = self.store.token_new("导出用", "某公司", "operator")
        pack = self.store.token_export()
        self.assertEqual(pack["kind"], "anlangen-token-ledger")
        self.assertTrue(pack["verify"]["ok"])
        text = json.dumps(pack, ensure_ascii=False)
        self.assertNotIn(got["token"], text, "备案包可以外发，绝不能带明文")
        self.assertIn(got["tid"], text)
        # 外发的那份文件也得在
        self.assertTrue(os.path.exists(os.path.join(self.dir, "tokens_backup.json")))

    # ---------------- 文档库（插件入口） ----------------
    def test_doc_ingest_dedupes_by_fingerprint(self):
        a = {"title": "巴西 INMETRO 新规", "text": "第 1 条 …", "lang": "pt",
             "level": "private", "source": "inmetro.gov.br"}
        r1 = self.store.doc_ingest([a], "lqa-parser", "0.1.0")
        self.assertEqual((r1["added"], r1["updated"]), (1, 0))
        b = dict(a, title="巴西 INMETRO 新规（改名）")
        r2 = self.store.doc_ingest([b], "lqa-parser", "0.1.0")
        self.assertEqual((r2["added"], r2["updated"]), (0, 1),
                         "同一份文件换名字必须认出来，否则重复入库")
        self.assertEqual(self.store.doc_count(), 1)
        row = self.store.doc_list(5)[0]
        self.assertEqual(row["title"], "巴西 INMETRO 新规（改名）")
        self.assertEqual(row["level"], "private")

    def test_doc_ingest_keeps_level_and_tags(self):
        self.store.doc_ingest([{"title": "北美政策", "text": "x" * 10,
                                "level": "shared", "tags": ["政策", "北美"]}], "p", "1")
        row = self.store.doc_list(5)[0]
        self.assertEqual(row["level"], "shared")
        self.assertIn("北美", row["tags"])
        self.assertEqual(row["words"], 10)


class TokenHttpTest(unittest.TestCase):
    """HTTP 契约：operator 进不了站主台，owner 能发牌，导出的头是附件。"""

    @classmethod
    def setUpClass(cls):
        import threading
        from http.server import ThreadingHTTPServer
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        sys.path.insert(0, root)
        sys.argv = [sys.argv[0]]
        import server as srv
        cls.srv = srv
        d = tempfile.mkdtemp()
        srv.store = Store(os.path.join(d, "h.db"), audit_path=os.path.join(d, "a.jsonl"))
        srv._admin_token_cache["t"] = ""
        srv._admin_token_cache.pop("t", None)
        os.environ["ANLANGEN_ADMIN_TOKEN"] = "owner-http-test"
        srv.store.token_ensure_legacy("owner-http-test")
        cls.httpd = ThreadingHTTPServer(("127.0.0.1", 0), srv.Handler)
        cls.port = cls.httpd.server_address[1]
        threading.Thread(target=cls.httpd.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        os.environ.pop("ANLANGEN_ADMIN_TOKEN", None)

    def _get(self, path, token):
        import urllib.error
        import urllib.request
        req = urllib.request.Request("http://127.0.0.1:%d%s" % (self.port, path),
                                     headers={"X-Anlangen-Admin": token})
        try:
            with urllib.request.urlopen(req, timeout=8) as r:
                return r.status, json.loads(r.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read().decode("utf-8") or "{}")

    def test_operator_cannot_enter_owner_console(self):
        got = self.srv.store.token_new("施工组", "", "operator")
        code, body = self._get("/api/owner/tokens", got["token"])
        self.assertEqual(code, 403)
        self.assertIn("owner", body.get("error", ""))

    def test_owner_can_list_and_issue(self):
        code, body = self._get("/api/owner/tokens", "owner-http-test")
        self.assertEqual(code, 200)
        self.assertTrue(body["ok"])
        self.assertTrue(body["verify"]["ok"])
        self.assertTrue(any(t["tid"] == "tk_owner" for t in body["tokens"]))


if __name__ == "__main__":
    unittest.main()
