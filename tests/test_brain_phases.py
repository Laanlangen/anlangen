"""二期/三期/四期测试：版式记忆+词典归纳、分类/关键句/校准、红蓝双通道与airgap。"""
from __future__ import annotations

import os
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from anlangen.brain import store, learn, model, blue  # noqa: E402

TRADE = os.path.join(ROOT, "examples", "trade")
REAL = os.path.join(ROOT, "examples", "real")


def _text(base: str, name: str) -> str:
    with open(os.path.join(base, name), encoding="utf-8") as f:
        return f.read()


class _BrainBase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.mkdtemp(prefix="anlangen_phases_")
        cls._old = os.environ.get("ANLANGEN_BRAIN_DIR")
        cls._old_air = os.environ.get("ANLANGEN_AIRGAP")
        os.environ["ANLANGEN_BRAIN_DIR"] = os.path.join(cls._tmp, "brain")
        os.environ.pop("ANLANGEN_AIRGAP", None)

    @classmethod
    def tearDownClass(cls):
        if cls._old is None:
            os.environ.pop("ANLANGEN_BRAIN_DIR", None)
        else:
            os.environ["ANLANGEN_BRAIN_DIR"] = cls._old
        if cls._old_air is None:
            os.environ.pop("ANLANGEN_AIRGAP", None)
        else:
            os.environ["ANLANGEN_AIRGAP"] = cls._old_air


class TestPhase2Learn(_BrainBase):
    A = ("采购公告\n项目编号：ZX-2025-001\n质保期：验收合格后24个月\n"
         "联系人：张三 电话 13800138000\n预算金额：120.5万元\n日期：2025年12月11日\n")
    B = ("采购公告\n项目编号：ZX-2026-009\n质保期：交付后12个月\n"
         "联系人：李四 电话 13900139000\n预算金额：88万元\n日期：2026年01月05日\n")
    C = ("采购公告\n项目编号：ZX-2027-010\n质保期：到货后36个月\n"
         "联系人：王五 电话 13700137000\n预算金额：66万元\n日期：2027年02月01日\n")

    def test_layout_memory_and_learned_template(self):
        org = "ORG-LEARN-1"
        d1 = store.extract_doc(org, self.A, title="采购公告A")
        self.assertTrue(d1["layout"]["matched"] is False)
        self.assertEqual(d1["layout"]["seen"], 1)

        d2 = store.extract_doc(org, self.B, title="采购公告B")
        self.assertTrue(d2["layout"]["matched"])
        self.assertGreaterEqual(d2["layout"]["similarity"], 0.7)
        self.assertEqual(d2["layout"]["seen"], 2)

        # 人工教一次：质保期 -> 下一次同类文件自动抽出来（待核）
        t = learn.teach(org, d1["id"], "warranty", "质保期", value="验收合格后24个月")
        self.assertTrue(t["ok"])
        self.assertFalse(t["promote_to_auto"])
        d3 = store.extract_doc(org, self.B.replace("ZX-2026-009", "ZX-2026-011"), title="B2")
        by = {f["field"]: f for f in d3["fields"]}
        self.assertIn("warranty", by)
        self.assertEqual(by["warranty"]["value"], "交付后12个月")
        self.assertEqual(by["warranty"]["status"], "review")
        self.assertTrue(by["warranty"]["rule_id"].startswith("learned:tpl_"))
        self.assertGreaterEqual(d3["learned"]["added"], 1)

        # 同一模板教满 3 次 -> 后续自动通过
        learn.teach(org, d1["id"], "warranty", "质保期", value="验收合格后24个月")
        t3 = learn.teach(org, d1["id"], "warranty", "质保期", value="验收合格后24个月")
        self.assertTrue(t3["promote_to_auto"])
        d4 = store.extract_doc(org, self.C, title="采购公告C")
        by4 = {f["field"]: f for f in d4["fields"]}
        self.assertEqual(by4["warranty"]["status"], "auto")
        self.assertEqual(by4["warranty"]["value"], "到货后36个月")

        # 被否决的模板不再命中
        rej = learn.reject_field(org, d4["id"], by4["warranty"]["id"])
        self.assertTrue(rej["ok"])
        d5 = store.extract_doc(org, self.B.replace("ZX-2026-009", "ZX-2026-012"), title="B3")
        self.assertNotIn("warranty", {f["field"] for f in d5["fields"]})
        lex = learn.lexicon(org)
        self.assertTrue(any(x["field"] == "warranty" and x["rejections"] >= 1
                            for x in lex["templates"]))

    def test_review_induce_template_and_lexicon(self):
        org = "ORG-LEARN-2"
        t = _text(REAL, "ccgp_t20251120_25734773.txt")
        got = store.extract_doc(org, t, title="政采公告")
        weak = [f for f in got["fields"] if f["status"] == "review"][0]
        rv = store.review(org, got["id"], weak["id"], "confirm", by_tid="tk1", by_label="张工")
        self.assertTrue(rv["ok"])
        lex = learn.lexicon(org)
        self.assertGreaterEqual(lex["count"], 1)
        tpl = lex["templates"][0]
        self.assertEqual(tpl["field"], weak["field"])
        self.assertEqual(tpl["confirms"], 1)
        self.assertEqual(tpl["kind"], "text")
        # 再确认一次同一模板 -> confirms=2
        got2 = store.extract_doc(org, _text(TRADE, "ccgp_jlu_wt25105.txt"), title="招标公告")
        weak2 = [f for f in got2["fields"] if f["status"] == "review"][0]
        store.review(org, got2["id"], weak2["id"], "confirm")
        lex2 = learn.lexicon(org)
        self.assertTrue(any(x["confirms"] >= 2 for x in lex2["templates"]))


    def test_zero_annotation_passive_accept_promotes(self):
        org = "ORG-PASSIVE-1"
        d1 = store.extract_doc(org, self.A, title="采购公告A")
        learn.teach(org, d1["id"], "warranty", "质保期", value="验收合格后24个月")
        # 员工不逐条标注，只是每次「整单采用」新文件
        for i in range(4):
            txt = ("采购公告\n项目编号：ZX-2026-%03d\n质保期：交付后%d个月\n"
                   "联系人：李四 电话 13900139000\n预算金额：88万元\n日期：2026年01月05日\n" % (100 + i, 10 + i))
            di = store.extract_doc(org, txt, title="B%d" % i)
            wf = [f for f in di["fields"] if f["field"] == "warranty"][0]
            self.assertEqual(wf["status"], "review")
            self.assertEqual(wf["conf"], 0.84)
            acc = store.accept_doc(org, di["id"], by_label="员工")
            self.assertTrue(acc["ok"])
            self.assertGreaterEqual(acc["accepted"], 1)
            self.assertGreaterEqual(acc["learned_pending"], 1)
        w = [x for x in learn.lexicon(org)["templates"] if x["field"] == "warranty"][0]
        self.assertEqual(w["confirms"], 1)
        self.assertEqual(w["passive"], 4)
        self.assertGreaterEqual(w["effective"], 3.0)
        self.assertTrue(w["promoted"])
        # 下一次同版式直接自动，无需人再点任何东西
        dnext = store.extract_doc(org, self.B.replace("交付后12个月", "交付后18个月"), title="B-next")
        w2 = [f for f in dnext["fields"] if f["field"] == "warranty"][0]
        self.assertEqual(w2["status"], "auto")
        self.assertEqual(w2["value"], "交付后18个月")

    def test_correct_retrains_new_value_and_demotes_wrong_template(self):
        org = "ORG-CORRECT-1"
        d1 = store.extract_doc(org, self.A, title="采购公告A")
        learn.teach(org, d1["id"], "warranty", "质保期", value="验收合格后24个月")
        dB = store.extract_doc(org, self.B, title="采购公告B")
        w = [f for f in dB["fields"] if f["field"] == "warranty" and f["rule_id"].startswith("learned:tpl_")][0]
        self.assertEqual(w["status"], "review")
        rv = store.review(org, dB["id"], w["id"], "correct", value="12个月", by_label="王工")
        self.assertTrue(rv["ok"])
        lex = [x for x in learn.lexicon(org)["templates"] if x["field"] == "warranty"]
        # 新锚点按更正后的真实位置归纳（左锚点=质保期：交付后），错模板被记否决并停用
        self.assertTrue(any(x["sample"] == "12个月" and x["confirms"] >= 1 for x in lex))
        self.assertTrue(any(x["passive"] == 0 and x["confirms"] <= x["rejections"] for x in lex))
        # 下一份同措辞文件：错模板不再命中，新模板命中「18个月」
        txt = self.B.replace("交付后12个月", "交付后18个月")
        dC = store.extract_doc(org, txt, title="C")
        vals = [f for f in dC["fields"] if f["field"] == "warranty"]
        self.assertTrue(vals)
        self.assertEqual(vals[0]["value"], "18个月")
        self.assertEqual(vals[0]["status"], "review")


class TestPhase3Model(_BrainBase):
    def test_suggest_merges_foreign_trade_terms(self):
        org = "ORG-SUG-1"
        lc = _text(TRADE, "sec_lc_keyuan_2011.txt")
        got = store.extract_doc(org, lc, title="信用证")
        sug = store.suggest_for_doc(org, got["id"], 12)
        self.assertTrue(sug["ok"])
        self.assertTrue(any(t.get("source") == "en_term" and t.get("zh") for t in sug["terms"]),
                        "英文单证应给出带中文释义的术语候选")
        self.assertFalse(sug["uses_llm"])

    def test_classifier_prior_and_learned(self):
        org = "ORG-MODEL-1"
        lc = _text(TRADE, "sec_lc_keyuan_2011.txt")
        contract = _text(TRADE, "sse_603268_20251010.txt")
        tender = _text(TRADE, "ccgp_jlu_wt25105.txt")
        p = model.predict_classifier(org, lc)
        self.assertEqual(p["source"], "prior")
        self.assertEqual(p["label"], "跟单信用证")
        for text, label in ((lc, "跟单信用证"), (contract, "出口合同"), (tender, "招标公告")):
            tr = model.train_classifier(org, text, label)
            self.assertTrue(tr["ok"])
        for text, label in ((lc, "跟单信用证"), (contract, "出口合同"), (tender, "招标公告")):
            r = model.predict_classifier(org, text)
            self.assertEqual(r["source"], "learned")
            self.assertEqual(r["label"], label)
            self.assertGreater(r["confidence"], 0.4)

    def test_key_sentences_and_feedback(self):
        org = "ORG-KS-1"
        jlu = _text(TRADE, "ccgp_jlu_wt25105.txt")
        r = model.key_sentences(org, jlu, top=4)
        self.assertEqual(r["source"], "prior")
        self.assertEqual(len(r["sentences"]), 4)
        for s in r["sentences"]:
            self.assertEqual(jlu[s["start"]:s["end"]], s["text"])
            self.assertTrue(0 < s["score"] < 1)
        self.assertTrue(any("信用证" in s["text"] or "截止时间" in s["text"]
                            for s in r["sentences"]))
        got = store.extract_doc(org, jlu, title="招标")
        sents = model.split_sentences(jlu)
        flat = model.key_sentences(org, jlu, top=3)["sentences"]
        good = {flat[0]["idx"], flat[1]["idx"]}
        out = None
        for i in range(min(5, len(sents))):
            out = model.feedback_sentence(org, got["id"], i, 1 if i in good else 0,
                                          by_tid="tk1", by_label="李工")
            self.assertTrue(out["ok"])
        self.assertTrue(out["trained"])
        self.assertEqual(out["samples"], 5)
        r2 = model.key_sentences(org, jlu, top=3)
        self.assertEqual(r2["source"], "learned")

    def test_calibration_threshold(self):
        org = "ORG-CAL-1"
        for base, name in ((REAL, "ccgp_t20251120_25734773.txt"),
                           (TRADE, "ccgp_jlu_wt25105.txt")):
            got = store.extract_doc(org, _text(base, name), title=name)
            weak = [f for f in got["fields"] if f["status"] == "review"][0]
            self.assertEqual(weak["field"], "buyer")
            store.review(org, got["id"], weak["id"], "confirm", by_label="王工")
        rep = model.accuracy_report(org)
        self.assertEqual(rep["reviewed"], 2)
        self.assertEqual(rep["precision"], 1.0)
        self.assertEqual(rep["thresholds"]["buyer"], 0.85)
        f = rep["fields"]["buyer"]
        self.assertEqual(f["confirmed"], 2)
        self.assertEqual(f["precision"], 1.0)
        self.assertTrue(f["curve"][0]["recommended"])
        self.assertIn("wilson_low", f["curve"][0])
        self.assertIn("adjusted_rate", f["curve"][0])
        self.assertEqual(model.calibration_report(org, "buyer")["threshold"], 0.85)


class TestPhase4Blue(_BrainBase):
    def test_mask_and_restore(self):
        text = ("买方：北京阳光诺和药物研究股份有限公司，联系人：张三，电话13800138000，"
                "邮箱sales@example.com，合同金额 USD14792760，编号91310115MA1K4R803D。"
                "卖方：北京阳光诺和药物研究股份有限公司。")
        masked, mapping, counts = blue.mask_text(text)
        self.assertNotIn("北京阳光诺和", masked)
        self.assertNotIn("张三", masked)
        self.assertNotIn("13800138000", masked)
        self.assertNotIn("sales@example.com", masked)
        self.assertNotIn("USD14792760", masked)
        self.assertNotIn("91310115MA1K4R803D", masked)
        self.assertIn("<ORG_1>", masked)
        self.assertIn("<PERSON_1>", masked)
        self.assertEqual(masked.count("<ORG_1>"), 2)  # 同一实体一致占位符
        self.assertEqual(counts.get("ORG"), 1)
        self.assertEqual(blue.unmask(masked, mapping), text)

    def test_mask_lc_companies_and_amount(self):
        lc = _text(TRADE, "sec_lc_keyuan_2011.txt")
        masked, mapping, counts = blue.mask_text(lc)
        self.assertNotIn("NINGBO KEYUAN", masked)
        self.assertNotIn("USD14792760", masked)
        self.assertIn("<ORG_", masked)
        self.assertIn("<AMOUNT_", masked)
        self.assertEqual(blue.unmask(masked, mapping), lc)

    def test_preview_consent_send_ledger(self):
        org = "ORG-BLUE-1"
        text = ("请把这条要求翻成英文：甲方北京阳光诺和药物研究股份有限公司应在收到信用证后"
                "120日内发货，联系人：张三，金额 USD14792760。")
        pv = blue.preview(org, text, purpose="翻译")
        self.assertTrue(pv["ok"])
        self.assertNotIn("北京阳光诺和", pv["masked"])
        self.assertNotIn("张三", pv["masked"])
        self.assertNotIn("USD14792760", pv["masked"])
        self.assertFalse(pv["airgap"])
        self.assertEqual(blue.egress_report(org)["count"], 0)

        seen = {}

        def fake_llm(masked):
            seen["masked"] = masked
            return "TRANSLATED: " + masked

        bad = blue.send(org, pv["session_id"], consent=False, caller=fake_llm)
        self.assertFalse(bad["ok"])
        self.assertEqual(bad["blocked"], "no_consent")
        self.assertEqual(blue.egress_report(org)["count"], 0)
        self.assertNotIn("masked", seen)

        ok = blue.send(org, pv["session_id"], consent=True, purpose="翻译",
                       by_who="张工", caller=fake_llm)
        self.assertTrue(ok["ok"])
        self.assertTrue(ok["uses_llm"])
        self.assertIn("北京阳光诺和药物研究股份有限公司", ok["result"])
        self.assertIn("张三", ok["result"])
        self.assertNotIn("北京阳光诺和", seen["masked"])
        self.assertIn("<ORG_1>", seen["masked"])
        self.assertEqual(ok["egress"]["prev_hash"], "GENESIS")
        rep = blue.egress_report(org)
        self.assertEqual(rep["count"], 1)
        self.assertTrue(rep["chain_ok"])
        self.assertEqual(rep["records"][0]["by_who"], "张工")

        again = blue.send(org, pv["session_id"], consent=True, caller=fake_llm)
        self.assertFalse(again["ok"])
        self.assertEqual(blue.egress_report(org)["count"], 1)

        # 第二次任务形成哈希链
        pv2 = blue.preview(org, "第二条：受益人为 MERCURIA ENERGY TRADING PTE LTD.，金额 USD500。")
        ok2 = blue.send(org, pv2["session_id"], consent=True, by_who="张工", caller=fake_llm)
        self.assertTrue(ok2["ok"])
        rep2 = blue.egress_report(org)
        self.assertEqual(rep2["count"], 2)
        self.assertEqual(rep2["records"][1]["prev_hash"], rep2["records"][0]["hash"])
        self.assertTrue(rep2["chain_ok"])

    def test_airgap_blocks_and_zero_proof(self):
        org = "ORG-BLUE-2"
        os.environ["ANLANGEN_AIRGAP"] = "1"
        try:
            st = blue.status()
            self.assertTrue(st["airgap"])
            self.assertIn("disabled", st["blue"])
            pv = blue.preview(org, "北京阳光诺和药物研究股份有限公司 金额 100 万元")
            self.assertTrue(pv["airgap"])
            called = []
            res = blue.send(org, pv["session_id"], consent=True,
                            caller=lambda m: called.append(m) or "x")
            self.assertFalse(res["ok"])
            self.assertEqual(res["blocked"], "airgap")
            self.assertEqual(called, [])
            rep = blue.egress_report(org)
            self.assertEqual(rep["count"], 0)
            self.assertTrue(rep["airgap"])
            proof = blue.zero_egress_proof(org)
            self.assertTrue(proof["zero_egress"])
            self.assertEqual(len(proof["proof_sha256"]), 64)
        finally:
            os.environ.pop("ANLANGEN_AIRGAP", None)

    def test_tamper_detection(self):
        org = "ORG-BLUE-3"
        pv = blue.preview(org, "联系人：张三，金额 100 万元")
        blue.send(org, pv["session_id"], consent=True, by_who="审计",
                  caller=lambda m: "ok " + m)
        self.assertTrue(blue.egress_report(org)["chain_ok"])
        with store._conn(org) as c:
            c.execute("UPDATE egress SET masked_sha='deadbeef' WHERE id=1")
            c.commit()
        self.assertFalse(blue.egress_report(org)["chain_ok"])


if __name__ == "__main__":
    unittest.main()
