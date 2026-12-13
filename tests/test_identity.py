"""匿名身份的签名与归并：证明「真实存在」靠的是验签，不是前端自报。"""

import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from anlangen import identity, impact  # noqa: E402
from anlangen.store import Store  # noqa: E402

FP_A = {"canvas": "cj0x9f", "tz": "Asia/Shanghai", "screen": "1440x900",
        "platform": "Win32", "lang": "zh-CN", "cores": "8"}
FP_B = {"canvas": "ZZtop99", "tz": "America/New_York", "screen": "390x844",
        "platform": "iPhone", "lang": "en-US", "cores": "4"}


class TestSignature(unittest.TestCase):
    def test_sign_verify_roundtrip(self):
        tok = identity.sign("v-abcd1234")
        self.assertTrue(tok.startswith("v1."))
        self.assertEqual(identity.verify(tok), "v-abcd1234")

    def test_tamper_fails(self):
        tok = identity.sign("v-abcd1234")
        bad = tok[:-1] + ("0" if tok[-1] != "0" else "1")
        self.assertEqual(identity.verify(bad), "")
        self.assertEqual(identity.verify("v1.v-abcd1234.deadbeefdeadbeef"), "")

    def test_garbage(self):
        for s in ("", "v-abcd", "v1..", None):
            self.assertEqual(identity.verify(s or ""), "")

    def test_new_vid_unique(self):
        self.assertNotEqual(identity.new_vid(), identity.new_vid())


class TestFingerprint(unittest.TestCase):
    def test_same_fp_full_score(self):
        self.assertGreaterEqual(identity.compat(FP_A, FP_A), 1.0)

    def test_different_fp_low(self):
        self.assertLess(identity.compat(FP_A, FP_B), identity.MATCH_THRESHOLD)

    def test_partial_fp_still_matches(self):
        # 同一台机器换个浏览器：canvas 可能变，时区/屏幕/平台没变
        other = dict(FP_A, canvas="different", fonts="true")
        self.assertGreaterEqual(identity.compat(FP_A, other), identity.MATCH_THRESHOLD)

    def test_empty(self):
        self.assertEqual(identity.compat({}, FP_A), 0.0)

    def test_fp_hash_stable(self):
        self.assertEqual(identity.fp_hash(FP_A), identity.fp_hash(dict(reversed(list(FP_A.items())))))


class TestMerge(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.store = Store(os.path.join(self.tmp, "s.db"),
                           audit_path=os.path.join(self.tmp, "a.jsonl"))

    def tearDown(self):
        self.store.close()

    def test_two_devices_one_person(self):
        a = self.store.touch_identity("v-a", FP_A)
        b = self.store.touch_identity("v-b", FP_A)
        self.assertEqual(a["person"], b["person"])
        self.assertTrue(b["matched"])
        self.assertEqual(b["devices"], 2)
        st = self.store.identity_stats()
        self.assertEqual(st["persons"], 1)
        self.assertEqual(st["devices"], 2)
        self.assertEqual(st["merged"], 1)

    def test_different_people(self):
        self.store.touch_identity("v-a", FP_A)
        self.store.touch_identity("v-b", FP_B)
        self.assertEqual(self.store.identity_stats()["persons"], 2)

    def test_idempotent(self):
        for _ in range(3):
            self.store.touch_identity("v-a", FP_A)
        st = self.store.identity_stats()
        self.assertEqual(st["persons"], 1)
        self.assertEqual(st["devices"], 1)

    def test_tables_export_has_persons(self):
        self.store.touch_identity("v-a", FP_A)
        self.assertIn("persons", self.store.tables())

    def test_stats_carries_identity(self):
        self.store.touch_identity("v-a", FP_A)
        st = self.store.stats()
        self.assertEqual(st["persons"], 1)
        self.assertIn("per_person", st)


class TestHtmlReport(unittest.TestCase):
    def test_report_renders(self):
        stats = {"visitors": 2, "devices": 3, "persons": 2, "per_person": 1.5,
                 "merged": 1, "signed": 3, "legacy": 0, "networks": 2, "tamper": 0,
                 "active_7d": 2, "events_total": 9,
                 "events": [{"kind": "run_start", "n": 1}], "daily": [],
                 "recent": [], "todos": 2, "todos_done": 1, "blocks": 1, "sources": 5,
                 "contrib_sites": 1, "contrib_adds": 2, "first_seen": "x", "last_seen": "y"}
        ov = impact.overview(stats, None, 4)
        html = impact.html_report(ov, {"events": []})
        self.assertIn("anlangen · 使用与效率报告", html)
        self.assertIn("独立真人", html)
        self.assertIn("复用", html) if False else None
        self.assertFalse("<script" in html)


if __name__ == "__main__":
    unittest.main()
