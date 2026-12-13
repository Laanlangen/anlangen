"""截图识别的规则解析 + 看板估算口径：这两块是纯函数，直接测。"""

import os
import sys
import unittest
from datetime import date

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from anlangen import vision, impact  # noqa: E402


class TestParseText(unittest.TestCase):
    def test_weekday_time_and_label(self):
        r = vision.parse_text("周一 9:00-11:00 采集实习信息", today=date(2026, 3, 4))
        self.assertEqual(len(r["blocks"]), 1)
        b = r["blocks"][0]
        self.assertEqual((b["weekday"], b["start_hour"], b["end_hour"]), (1, 9, 11))
        self.assertEqual(b["label"], "采集实习信息")

    def test_chinese_time_forms(self):
        r = vision.parse_text("星期二 14时到16时 写周报\n礼拜5 20:30~22:00 英语", today=date(2026, 3, 4))
        self.assertEqual(len(r["blocks"]), 2)
        self.assertEqual(r["blocks"][0]["weekday"], 2)
        self.assertEqual(r["blocks"][1]["weekday"], 5)
        self.assertEqual(r["blocks"][1]["end_hour"], 22)

    def test_minutes_round_up(self):
        r = vision.parse_text("周三 09:30-11:20 面试", today=date(2026, 3, 4))
        self.assertEqual(r["blocks"][0]["start_hour"], 9)
        self.assertEqual(r["blocks"][0]["end_hour"], 12)

    def test_date_becomes_todo(self):
        r = vision.parse_text("3月5日 交材料", today=date(2026, 3, 4))
        self.assertEqual(r["todos"][0]["date"], "2026-03-05")
        self.assertEqual(r["todos"][0]["text"], "交材料")

    def test_weekday_todo_resolves_upcoming_date(self):
        # 2026-03-04 是周三；写「周五」应落到 03-06
        r = vision.parse_text("周五 提交季度总结", today=date(2026, 3, 4))
        self.assertEqual(r["todos"][0]["date"], "2026-03-06")

    def test_noise_and_dedup(self):
        text = "页码 3\n***\n周一 9:00-10:00 例会\n周一 9:00-10:00 例会\n• 买打印纸"
        r = vision.parse_text(text, today=date(2026, 3, 4))
        self.assertEqual(len(r["blocks"]), 1)
        self.assertEqual([t["text"] for t in r["todos"]], ["买打印纸"])

    def test_empty(self):
        self.assertEqual(vision.parse_text("")["blocks"], [])

    def test_todo_hint_turns_blocks_into_todos(self):
        r = vision.parse_text("周三 9:00-11:00 开会", today=date(2026, 3, 4), hint="todo")
        self.assertEqual(r["blocks"], [])
        self.assertEqual(r["todos"][0]["text"], "开会")
        self.assertEqual(r["todos"][0]["date"], "2026-03-04")

    def test_normalize_rejects_bad_ranges(self):
        got = vision._normalize({"blocks": [
            {"weekday": 8, "start_hour": 9, "end_hour": 10, "label": "x"},
            {"weekday": 3, "start_hour": 11, "end_hour": 9, "label": "y"},
            {"weekday": 3, "start_hour": 9, "end_hour": 12, "label": "写方案"}],
            "todos": [{"date": "不是日期", "text": "交表"}, {"text": "打电话"}]}, "test-model")
        self.assertEqual(len(got["blocks"]), 1)
        self.assertEqual(got["blocks"][0]["label"], "写方案")
        self.assertEqual(len(got["todos"]), 2)
        self.assertTrue(got["todos"][0]["date"].count("-") == 2)


class TestImpact(unittest.TestCase):
    def _stats(self):
        return {"visitors": 4, "active_7d": 3, "events_total": 20,
                "persons": 3, "devices": 4, "per_person": 1.33, "merged": 1,
                "signed": 4, "legacy": 0, "networks": 2, "tamper": 0,
                "events": [{"kind": "run_start", "n": 2}, {"kind": "add_source", "n": 5}],
                "daily": [], "recent": [], "todos": 10, "todos_done": 6, "blocks": 3,
                "sources": 12, "contrib_sites": 4, "contrib_adds": 5,
                "contrib_visitors": 3, "first_seen": "2026-03-01T10:00:00",
                "last_seen": "2026-03-04T10:00:00"}

    def test_overview_math(self):
        ov = impact.overview(self._stats(), {"manual_min_per_run": 30,
                                             "read_min_per_item": 3,
                                             "add_min_per_source": 2}, intel=10)
        p = ov["estimate"]["parts_minutes"]
        self.assertEqual(p["collect"], 60)       # 2 轮 × 30
        self.assertEqual(p["read"], 30)          # 10 条 × 3
        self.assertEqual(p["register"], 20)      # (5 + 5) × 2
        self.assertEqual(ov["estimate"]["saved_minutes"], 110)
        self.assertEqual(ov["estimate"]["saved_hours"], 1.8)

    def test_markdown_has_tables(self):
        md = impact.markdown(impact.overview(self._stats(), None, 3))
        self.assertIn("## 使用与效率记录", md)
        self.assertIn("| 独立真人 | 3 |", md)
        self.assertIn("口径", md)


if __name__ == "__main__":
    unittest.main()
