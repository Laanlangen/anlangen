"""外贸单证字段族测试。夹具是三份公开可查的真实外贸文件（examples/trade/）。"""
from __future__ import annotations

import os
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from anlangen.brain import trade  # noqa: E402

TRADE = os.path.join(ROOT, "examples", "trade")


def _text(name: str) -> str:
    with open(os.path.join(TRADE, name), encoding="utf-8") as f:
        return f.read()


class TestTradeExtract(unittest.TestCase):
    def _check(self, text, r):
        for h in r["fields"]:
            self.assertEqual(text[h["start"]:h["end"]], h["value"], h["rule_id"])
            self.assertGreater(h["end"], h["start"])
        for c in r["conflicts"]:
            for v in c["values"]:
                self.assertEqual(text[v["start"]:v["end"]], v["value"])

    def test_real_swift_lc(self):
        t = _text("sec_lc_keyuan_2011.txt")
        r = trade.extract(t)
        self.assertFalse(r["uses_llm"])
        self.assertEqual(r["egress"], "none")
        self.assertEqual(r["conflicts"], [])
        self._check(t, r)
        by = {h["field"]: h for h in r["fields"]}
        self.assertEqual(by["lc_number"]["value"], "574LC1100896")
        self.assertEqual(by["lc_issue_date"]["norm"], "2011-10-14")
        self.assertEqual(by["lc_expiry"]["norm"], "2011-12-30 · SINGAPORE")
        self.assertEqual(by["lc_amount"]["norm"], "USD 14,792,760.00")
        self.assertEqual(by["lc_tolerance"]["norm"], "±10%")
        self.assertEqual(by["lc_partial"]["norm"], "不允许")
        self.assertEqual(by["lc_transship"]["norm"], "不允许")
        self.assertEqual(by["lc_loading"]["value"], "TALLINN, ESTONIA")
        self.assertEqual(by["lc_discharge"]["value"], "ONE SAFE PORT/BERTH, ZHOUSHAN, CHINA")
        self.assertEqual(by["lc_shipment"]["norm"], "2011-10-10")
        self.assertIn("STRAIGHT RUN LOW SULFUR FUEL OIL", by["lc_goods"]["norm"])
        for f in ("doc_invoice", "doc_bl", "doc_quality", "doc_quantity",
                  "doc_release", "doc_loi"):
            self.assertIn(f, by)
            self.assertEqual(by[f]["status"], "auto")
        self.assertIn("USD 75.00", by["lc_discrep_fee"]["norm"])
        self.assertEqual(by["lc_ucp600"]["value"], "UCP 600")
        self.assertIn("BENEFICIARY'S ACCOUNT", by["lc_charges"]["norm"])
        self.assertIn("5 DAYS AFTER", by["lc_presentation"]["norm"])
        self.assertGreaterEqual(len(r["fields"]), 27)

    def test_export_contract_notice(self):
        t = _text("sse_603268_20251010.txt")
        r = trade.extract(t)
        self.assertEqual(r["conflicts"], [])
        self._check(t, r)
        by = {h["field"]: h for h in r["fields"]}
        self.assertEqual(by["contract_subject"]["value"], "6艘30.6万吨超大型原油运输船（VLCC）")
        self.assertEqual(by["contract_amount"]["value"], "6-9亿美元")
        self.assertEqual(by["pay_currency"]["value"], "美元")
        self.assertIn("2026年下半年至2027年上半年", by["order_delivery"]["value"])
        self.assertIn("LMAA", by["dispute"]["value"])
        self.assertIn("伦敦仲裁", by["dispute"]["value"])
        self.assertEqual(by["contract_subject"]["status"], "auto")

    def test_import_tender_notice(self):
        t = _text("ccgp_jlu_wt25105.txt")
        r = trade.extract(t)
        self.assertEqual(r["conflicts"], [])
        self._check(t, r)
        by = {h["field"]: h for h in r["fields"]}
        self.assertEqual(by["performance"]["value"], "收到信用证后120日内发货")
        self.assertEqual(by["import_allowed"]["norm"], "允许进口")
        self.assertEqual(by["budget"]["norm"], "2500000 元")
        self.assertEqual(by["price_cap"]["norm"], "2350000 元")
        self.assertEqual(by["deadline"]["norm"], "2025-07-02 09:30")
        # 旧规则曾在「获取招标文件的地点…有限公司」上误报主体单位，已收紧
        self.assertNotIn("issuer", by)
        self.assertEqual(len(r["fields"]), 9)

    def test_terms_en_and_cn(self):
        lc = _text("sec_lc_keyuan_2011.txt")
        en = {x["term"]: x for x in trade.suggest_terms_en(lc, 12)}
        self.assertIn("BILL OF LADING", en)
        self.assertEqual(en["BILL OF LADING"]["zh"], "海运提单")
        self.assertIn("LETTER OF INDEMNITY", en)
        pos = en["BILL OF LADING"]["start"]
        self.assertEqual(lc[pos:pos + len("BILL OF LADING")], "BILL OF LADING")

        cn = {x["term"] for x in trade.suggest_terms_cn(_text("sse_603268_20251010.txt"), 10)}
        self.assertIn("原油运输船", cn)
        cn2 = {x["term"] for x in trade.suggest_terms_cn(_text("ccgp_jlu_wt25105.txt"), 10)}
        self.assertIn("合同履行期限", cn2)
        self.assertIn("招标文件", cn2)

    def test_old_fixture_counts_unchanged(self):
        real = os.path.join(ROOT, "examples", "real")
        with open(os.path.join(real, "customs_2025_58.txt"), encoding="utf-8") as f:
            t = f.read()
        r = trade.extract(t)
        self.assertEqual(r["stats"]["total"], 5)
        self.assertEqual(r["stats"]["auto"], 4)
        self.assertEqual(r["stats"]["review"], 1)


if __name__ == "__main__":
    unittest.main()
